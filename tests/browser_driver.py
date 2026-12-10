"""Chrome CDP pointer/keyboard evidence; separate headless test profile only."""
import base64
import json
from pathlib import Path
import time
import urllib.request
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = Path(__file__).resolve().parents[3] / 'outputs/delivery_closure_review_20261203/browser'
EVIDENCE.mkdir(exist_ok=True)


class Browser:
    def __init__(self, port=61275):
        tabs = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=10))
        tab = next(t for t in tabs if t['type'] == 'page')
        self.ws = connect(tab['webSocketDebuggerUrl'], max_size=64*1024*1024)
        self.counter = 0
        self.events = []

    def call(self, method, params=None):
        self.counter += 1
        self.ws.send(json.dumps({'id': self.counter, 'method': method, 'params': params or {}}))
        while True:
            r = json.loads(self.ws.recv(timeout=40))
            if 'method' in r:
                self.events.append(r)
            if r.get('id') == self.counter:
                if 'error' in r: raise RuntimeError(r['error'])
                return r.get('result', {})

    def evaluate(self, expression):
        r = self.call('Runtime.evaluate', {'expression': expression, 'returnByValue': True})
        if 'exceptionDetails' in r: raise RuntimeError(r['exceptionDetails'])
        return r.get('result', {}).get('value')

    def wait(self, expression, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            r = self.evaluate(expression)
            if r: return r
            time.sleep(.2)
        raise TimeoutError(expression + '\n' + str(self.evaluate('document.body.innerText'))[-6000:])

    def text(self, value):
        return 'document.body?.innerText.includes(' + json.dumps(value) + ')'

    def click(self, expression):
        self.wait('!!(' + expression + ')')
        self.evaluate('(' + expression + ').scrollIntoView({block:"center"})')
        point = self.evaluate('(()=>{const r=(' + expression + ').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()')
        self.call('Input.dispatchMouseEvent', {'type': 'mousePressed', **point, 'button': 'left', 'clickCount': 1})
        self.call('Input.dispatchMouseEvent', {'type': 'mouseReleased', **point, 'button': 'left', 'clickCount': 1})
        time.sleep(.4)

    def click_text(self, value, tag='button'):
        expr = '[...document.querySelectorAll(' + json.dumps(tag) + ')].find(e=>e.textContent.trim()===' + json.dumps(value) + ')'
        self.wait('!!(' + expr + ') && !(' + expr + ').disabled')
        self.click(expr)

    def fill(self, label, value, area=False):
        kind = 'stTextArea' if area else 'stTextInput'
        tag = 'textarea' if area else 'input'
        expr = ('[...document.querySelectorAll(\'[data-testid="' + kind + '"]\')].find(e=>e.innerText.includes('
                + json.dumps(label) + ')).querySelector(' + json.dumps(tag) + ')')
        self.wait('!!(' + expr + ')')
        self.evaluate('(()=>{const e=' + expr + ';e.focus();e.select();})()')
        self.call('Input.insertText', {'text': value})
        self.call('Input.dispatchKeyEvent', {'type': 'keyDown', 'key': 'Tab', 'code': 'Tab', 'windowsVirtualKeyCode': 9})
        self.call('Input.dispatchKeyEvent', {'type': 'keyUp', 'key': 'Tab', 'code': 'Tab', 'windowsVirtualKeyCode': 9})
        time.sleep(.2)

    def choose(self, label, value):
        expr = '[...document.querySelectorAll(\'[data-testid="stSelectbox"]\')].find(e=>e.innerText.includes(' + json.dumps(label) + '))'
        self.wait('!!(' + expr + ')')
        self.click('(' + expr + ').querySelector(\'[data-baseweb="select"]\')')
        option = '[...document.querySelectorAll(\'[role="option"]\')].find(e=>e.textContent.includes(' + json.dumps(value) + '))'
        self.click(option)

    def screenshot(self, name):
        r = self.call('Page.captureScreenshot', {'format': 'png', 'captureBeyondViewport': False})
        (EVIDENCE / name).write_bytes(base64.b64decode(r['data']))

    def size(self, width, height):
        self.call('Emulation.setDeviceMetricsOverride', {'width': width, 'height': height, 'deviceScaleFactor': 1, 'mobile': False})


if __name__ == '__main__':
    b = Browser()
    b.size(1440, 1000)
    b.call('Page.navigate', {'url': 'http://127.0.0.1:61274'})
    b.wait(b.text('新建模拟体验项目'))
    b.screenshot('home_light.png')
    print(b.evaluate('JSON.stringify([...document.querySelectorAll("button")].map(x=>({text:x.innerText,aria:x.getAttribute("aria-label"),title:x.getAttribute("title")})))'))
    b.ws.close()
