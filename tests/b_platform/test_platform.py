"""Run from repository root with unittest discover."""
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import requests
import uvicorn

ROOT = Path(__file__).resolve().parents[2]


def example(name):
    return json.loads((ROOT/'contracts/examples'/f'{name}.json').read_text('utf8'))


class Platform(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.env = patch.dict(os.environ,REQ_DB=cls.temp.name+'/test.sqlite',REQ_DEMO='1',
                             INTERNAL_TOKEN='test-only',MODEL_MODE='mock',REQ_ROUTERS='')
        cls.env.start()
        from backend.main import app
        sock = socket.socket()
        sock.bind(('127.0.0.1',0))
        cls.base = 'http://127.0.0.1:'+str(sock.getsockname()[1])
        cls.server = uvicorn.Server(uvicorn.Config(app,log_level='error'))
        cls.thread = threading.Thread(target=cls.server.run,kwargs={'sockets':[sock]},daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started:
                return
            time.sleep(.05)
        raise RuntimeError('server start failed')

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(5)
        cls.env.stop()
        cls.temp.cleanup()

    def call(self, path, data=None, expected=200, **opts):
        r = requests.request('GET' if data is None and 'files' not in opts else 'POST',
                             self.base+'/api/v1/'+path,json=data,timeout=5,**opts)
        self.assertEqual(r.status_code,expected,r.text)
        return r.json() if 'json' in r.headers['content-type'] else r.content

    def setUp(self):
        task = self.call('tasks',example('TaskCreate'),201)
        self.tid = task['state']['task_id']
        self.path = 'tasks/'+self.tid
        self.auth = {'Authorization':'Bearer test-only'}

    def test_revision_and_retry(self):
        def cmd(action,rev,code=200,**args):
            return self.call(self.path+'/commands',dict(action=action,revision=rev,**args),code)['state' if code==200 else 'code']
        cmd('approve',0,409)
        self.assertEqual(cmd('fail_demo',0)['status'],'failed')
        cmd('retry',0,409)
        self.assertEqual(cmd('retry',1)['next_step'],'ingest')
        cmd('step',2,step='ingest')
        self.assertEqual(cmd('run',3)['status'],'needs_answer')
        cmd('answer',4,issue_id='I01',text='不可复用')
        self.assertEqual(cmd('run',5)['status'],'needs_review')
        cmd('reject',6,reviewer='D',text='补证')
        self.assertEqual(self.call(self.path)['state']['next_step'],'extract')

    def test_gateway(self):
        data = dict(example('ModelIn'),task_id=self.tid,prompt='Bearer private 13812345678')
        self.call('model/invoke',data,403)
        out = self.call('model/invoke',data,headers=self.auth)
        self.assertEqual(out['mode'],'mock')
        with patch.dict(os.environ,MODEL_MODE='live',MODEL_URL=''):
            self.call('model/invoke',data,503,headers=self.auth)
        events = self.call(self.path+'/events')
        self.assertEqual([e['status'] for e in events],['ok','error'])
        self.assertNotIn('13812345678',str(events))
        self.assertNotIn('private',str(events))
        self.assertEqual(self.call(self.path)['state']['revision'],0)

    def test_live_adapter(self):
        with patch.dict(os.environ,MODEL_MODE='live',MODEL_URL='https://example.invalid',MODEL_KEY='fake',MODEL_NAME='demo'), patch('requests.post') as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {'choices':[{'message':{'content':'模拟上游响应'}}]}
            data = dict(example('ModelIn'),task_id=self.tid)
            self.assertEqual(self.call('model/invoke',data,headers=self.auth)['content'],'模拟上游响应')

    def test_submission(self):
        data = dict(batch_id='B1',row=2,copy_text='中'*50,authorized=True)
        path = 'sandbox/submissions'
        self.call(path,dict(data,authorized=False),403)
        self.call(path,dict(data,copy_text='短'),422)
        first = self.call(path,data)
        self.assertFalse(first['duplicate'])
        self.assertEqual(self.call(path,data),dict(first,duplicate=True))
        self.call(path,dict(data,copy_text='中'*51),409)

    def test_file(self):
        files = {'file':('材料.txt',b'abc','text/plain')}
        self.call('files',files=files,expected=403)
        ref = self.call('files',files=files,expected=201,headers=self.auth)
        self.assertEqual(ref['name'],'材料.txt')
        path = 'files/'+ref['file_id']
        self.call(path,expected=403)
        self.assertEqual(self.call(path,headers=self.auth),b'abc')
        self.call('files',files={'file':('../bad',b'x')},expected=400,headers=self.auth)

    def test_bad_source(self):
        data = example('TaskCreate')
        data['sources'] *= 2
        self.call('tasks',data,422)
        self.call('tasks/missing',expected=404)

    @unittest.skipUnless(os.getenv('UI_TEST')=='1','optional Chrome smoke test')
    def test_browser(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome',headless=True)
            page = browser.new_page()
            page.set_default_timeout(4500)
            page.on('dialog',lambda d:d.accept('确认'))
            page.goto(self.base)
            page.wait_for_selector('text=模拟联调 · mock')
            def click(label):
                page.get_by_role('button',name=label,exact=True).click()
            click('＋ 新建任务')
            click('创建并打开')
            click('模拟一次失败')
            click('重试')
            click('一键运行')
            click('提交澄清')
            click('一键运行')
            click('批准')
            click('08 验证')
            page.wait_for_selector('text=流程结束，请核对测试结果')
            tid = page.locator('#recent').input_value()
            page.reload()
            page.wait_for_selector('text=流程结束，请核对测试结果')
            self.assertEqual(tid,page.locator('#recent').input_value())
            self.assertEqual(page.locator('#steps button').count(),8)
            self.assertEqual(page.locator('#app[data-v-app]').count(),1)
            self.assertEqual(page.locator('#results details').count(),8)
            self.assertGreater(page.locator('#events details').count(),0)
            click('测试填报')
            page.fill('[name=batch_id]','UI-B')
            page.fill('[name=copy_text]','文'*55)
            page.check('[name=authorized]')
            click('提交')
            page.wait_for_selector('#submission output:has-text("已接收")')
            click('提交')
            page.wait_for_selector('#submission output:has-text("重复提交")')
            browser.close()
