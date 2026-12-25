"""No live network or project access. Fake the HTTP boundary, not gen_image."""
import io
import http.client
import ssl
import unittest
import urllib.error
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from core import llm

ROOT="https://relay.invalid/v1"
LOCAL="http://127.0.0.1:7890"


def rejected(code, data=b""):
    return urllib.error.HTTPError(ROOT,code,"",{},io.BytesIO(data))


class Routes(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.image=Path(self.tmp.name)/"sample.png"
        self.image.write_bytes(b"synthetic-fake-image")
        self.log=[]
        self.replies=[]
        def opener(route):
            class Transport:
                def open(_,req,timeout):
                    self.log.append((route,req))
                    result=self.replies.pop(0)
                    if isinstance(result,Exception):raise result
                    return io.BytesIO(result)
            return Transport()
        for mock in (patch.object(llm,"_AUTO_ROUTES",{}), patch.object(llm,"_PROXY_URL",""),
                     patch.object(llm,"_opener_for",opener),patch.object(llm.urllib.request,"getproxies",return_value={}),
                     patch.object(llm.urllib.request,"proxy_bypass",return_value=False)):
            mock.start()
            self.addCleanup(mock.stop)

    def edit(self):
        return llm.gen_image(ROOT+"/images/edits","fake-key","image","fake",image=self.image)

    def test_anonymous_probes_single_post_and_proxy_toggle(self):
        ok=b'{"data":[{"b64_json":"b2s="}]}'
        self.replies=[ConnectionResetError(),rejected(401),ok,ConnectionRefusedError(),b'{"data":[]}',ok]
        self.assertEqual(self.edit(),[b"ok"])
        llm.set_proxy("")
        self.assertEqual(self.edit(),[b"ok"])
        self.assertEqual([p for p,r in self.log],["",LOCAL,LOCAL,LOCAL,"",""])
        for proxy,req in self.log:
            if req.get_method()=="GET":
                self.assertEqual(req.full_url,ROOT+"/models")
                self.assertIsNone(req.data)
                self.assertIsNone(req.get_header("Authorization"))
            else:
                self.assertEqual(req.full_url,ROOT+"/images/edits")
                self.assertIn(b"synthetic-fake-image",req.data)

    def test_real_edit_error_body_is_read_once(self):
        for body,desc in [(b"error code: 1010","1010"),(b"forbidden","原因未明确"),(b"permission_denied","权限不足")]:
            self.replies=[rejected(401),rejected(403,body)]
            with self.assertRaisesRegex(llm.ApiError,desc) as caught:self.edit()
            self.assertEqual(caught.exception.status,403)
            self.assertFalse(caught.exception.retry_safe)
            self.assertFalse(llm._AUTO_ROUTES)
        self.assertEqual(len(self.log),6)

    def test_no_submission_on_probe_failure(self):
        for err in (rejected(403,b"1010"),rejected(429),rejected(302)):
            self.replies=[err]
            with self.assertRaises(llm.ApiError):self.edit()
        self.replies=[b"<html>login</html>"]+[ssl.SSLError()]*6
        with self.assertRaisesRegex(llm.ApiError,"未提交"):self.edit()
        self.assertEqual(len(self.log),10)
        self.assertTrue(all(not r.data and not r.get_header("Authorization") for _,r in self.log))

    def test_timeout_or_rejection_after_submission_never_replays(self):
        for err in (TimeoutError(),rejected(400,b"bad image"),rejected(503),rejected(401)):
            self.replies=[rejected(401),err]
            with self.assertRaises(llm.ApiError) as caught:self.edit()
            self.assertFalse(caught.exception.retry_safe)
        self.assertEqual(len(self.log),8)

    def test_only_explicit_optional_field_errors_allow_compatibility_retry(self):
        self.replies=[rejected(401),rejected(400,b"unsupported response_format"),b'{"data":[]}']
        self.edit()
        self.assertIn(b"response_format",self.log[1][1].data)
        self.assertNotIn(b"response_format",self.log[2][1].data)
        self.assertIn(b"synthetic-fake-image",self.log[2][1].data)

    def test_models_use_new_system_proxy_without_restarting(self):
        self.replies=[rejected(401),b'{"data":[{"id":"gpt-image-1"}]}']*2
        for proxy in ("http://127.0.0.1:8822","http://127.0.0.1:9911"):
            with patch.object(llm.urllib.request,"getproxies",return_value={"https":proxy}):
                self.assertEqual(llm.list_models(ROOT,"test")["image_count"],1)
            self.assertEqual(self.log[-1][0],proxy)
            self.assertFalse(self.log[-2][1].has_header("Authorization"))

    def test_cleartext_and_localhost_do_not_use_discovered_proxies(self):
        for root in ("http://relay.invalid","http://localhost:8000","https://127.0.0.1:8123","https://127.0.0.2","https://[::1]","https://192.168.1.8","https://studio.local"):
            self.assertEqual(list(llm._route_candidates(root,LOCAL)),[""])

    def test_chat_and_vision_use_verified_route(self):
        answer=b'{"choices":[{"message":{"content":"OK"}}]}'
        self.replies=[ConnectionResetError(),rejected(401),answer,rejected(401),answer]
        for call in (llm.text_chat,llm.vision_chat):
            self.assertEqual(call(ROOT,"test","sample","private-prompt"),"OK")
        self.assertEqual([p for p,r in self.log if r.data],[LOCAL,LOCAL])
        self.assertTrue(all(not r.has_header("Authorization") for p,r in self.log if not r.data))

    def test_non_http_local_service_does_not_interrupt_check(self):
        self.replies=[TimeoutError(),http.client.BadStatusLine("invalid"),rejected(401)]
        self.assertEqual(llm.check_route(ROOT)[1],"本机代理 7897")
        self.assertFalse(any(req.has_header("Authorization") for _,req in self.log))

    def test_missing_catalog_allows_manual_model(self):
        self.replies=[rejected(404),b'{"data":[{"b64_json":"b2s="}]}']
        self.assertEqual(self.edit(),[b"ok"])
        self.assertEqual(len(self.log),2)

    def test_text_only_catalog_is_not_a_list_of_image_models(self):
        self.replies=[rejected(401),b'{"data":[{"id":"gpt-4o"}]}']
        data=llm.list_models(ROOT,"test")
        self.assertEqual(data["all"],["gpt-4o"])
        self.assertEqual(data["models"],[])

    def test_invalid_port_rejected_before_network(self):
        for value in ("https://relay.invalid:99999","https://relay.invalid:abc"):
            with self.assertRaises(llm.ApiError):llm.check_route(value)
            with self.assertRaises(llm.ApiError):llm.proxy_url(value)
        self.assertFalse(self.log)
