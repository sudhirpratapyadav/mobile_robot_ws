#!/usr/bin/env python3
"""
Web-based teleop node.
- Serves an HTML page on http://<jetson-ip>:8080
- Browser connects via WebSocket and sends keydown/keyup events
- Node publishes geometry_msgs/Twist to /cmd_vel
"""

import asyncio
import json
import threading
import time
import http.server
import socketserver
from websockets.server import serve as ws_serve

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from geometry_msgs.msg import Twist

HTTP_PORT = 8080
WS_PORT   = 8081
DT        = 0.02   # 50 Hz control loop

HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Robot Teleop</title>
<style>
  body { background: #1a1a1a; color: #eee; font-family: monospace;
         display: flex; flex-direction: column; align-items: center;
         justify-content: center; height: 100vh; margin: 0; }
  h2   { margin-bottom: 8px; }
  #status { margin-bottom: 20px; color: #aaa; }
  .grid { display: grid; grid-template-columns: repeat(3, 70px);
          grid-template-rows: repeat(3, 70px); gap: 8px; }
  .key  { display: flex; align-items: center; justify-content: center;
          border: 2px solid #555; border-radius: 8px; font-size: 24px;
          background: #2a2a2a; transition: background 0.05s, border-color 0.05s; }
  .key.active { background: #1a6a1a; border-color: #4caf50; }
  .empty { border: none; background: transparent; }
  #vel { margin-top: 20px; color: #aaa; font-size: 13px; }
</style>
</head>
<body>
<h2>Robot Teleop</h2>
<div id="status">Connecting...</div>
<div class="grid">
  <div class="empty"></div>
  <div class="key" id="key-w">W</div>
  <div class="empty"></div>
  <div class="key" id="key-a">A</div>
  <div class="key" id="key-s">S</div>
  <div class="key" id="key-d">D</div>
</div>
<div id="vel">linear: 0.000 &nbsp; angular: 0.000</div>
<p style="color:#666;font-size:12px;margin-top:30px">
  Hold keys to move &nbsp;|&nbsp; multiple keys supported
</p>
<script>
const KEYS = new Set(['w','a','s','d']);
const WS_URL = 'ws://' + location.hostname + ':8081';
let ws, reconnectTimer;

function connect() {
  ws = new WebSocket(WS_URL);
  ws.onopen  = () => { document.getElementById('status').textContent = 'Connected'; };
  ws.onclose = () => {
    document.getElementById('status').textContent = 'Disconnected — retrying...';
    reconnectTimer = setTimeout(connect, 1500);
  };
  ws.onmessage = (e) => {
    const d = JSON.parse(e.data);
    document.getElementById('vel').innerHTML =
      'linear: ' + d.lin.toFixed(3) + ' &nbsp; angular: ' + d.ang.toFixed(3);
  };
}

function send(type, key) {
  if (ws && ws.readyState === WebSocket.OPEN)
    ws.send(JSON.stringify({type, key}));
}

document.addEventListener('keydown', (e) => {
  const k = e.key.toLowerCase();
  if (!KEYS.has(k) || e.repeat) return;
  e.preventDefault();
  document.getElementById('key-' + k)?.classList.add('active');
  send('down', k);
});

document.addEventListener('keyup', (e) => {
  const k = e.key.toLowerCase();
  if (!KEYS.has(k)) return;
  e.preventDefault();
  document.getElementById('key-' + k)?.classList.remove('active');
  send('up', k);
});

// Safety: release all keys when tab loses focus
window.addEventListener('blur', () => {
  KEYS.forEach(k => {
    document.getElementById('key-' + k)?.classList.remove('active');
    send('up', k);
  });
});

connect();
</script>
</body>
</html>
"""


class WebTeleop(Node):

    MOVEMENT = {'w', 's', 'a', 'd'}

    def __init__(self):
        super().__init__('web_teleop')
        qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
        self.pub = self.create_publisher(Twist, '/cmd_vel', qos)

        self.linear_max  = 0.4
        self.angular_max = 0.4
        self.accel       = 2.0
        self.decel       = 3.0

        self.cur_lin = 0.0
        self.cur_ang = 0.0

        self._pressed = set()
        self._lock    = threading.Lock()

        self.create_timer(DT, self._publish_cmd)

    def key_down(self, key):
        if key in self.MOVEMENT:
            with self._lock:
                self._pressed.add(key)

    def key_up(self, key):
        if key in self.MOVEMENT:
            with self._lock:
                self._pressed.discard(key)

    def _publish_cmd(self):
        with self._lock:
            pressed = set(self._pressed)

        target_lin = 0.0
        target_ang = 0.0
        if 'w' in pressed: target_lin += self.linear_max
        if 's' in pressed: target_lin -= self.linear_max
        if 'a' in pressed: target_ang += self.angular_max
        if 'd' in pressed: target_ang -= self.angular_max

        lin_rate = self.accel if abs(target_lin) >= abs(self.cur_lin) else self.decel
        ang_rate = self.accel if abs(target_ang) >= abs(self.cur_ang) else self.decel

        self.cur_lin = _step(self.cur_lin, target_lin, lin_rate)
        self.cur_ang = _step(self.cur_ang, target_ang, ang_rate)

        twist = Twist()
        twist.linear.x  = self.cur_lin
        twist.angular.z = self.cur_ang
        self.pub.publish(twist)

    def get_vel(self):
        return self.cur_lin, self.cur_ang

    def stop(self):
        with self._lock:
            self._pressed.clear()
        try:
            self.pub.publish(Twist())
        except Exception:
            pass


def _step(current, target, rate):
    delta = target - current
    step  = rate * DT
    if abs(delta) <= step:
        return target
    return current + step * (1 if delta > 0 else -1)


def _run_http():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(HTML.encode())
        def log_message(self, *args):
            pass  # suppress request logs

    with socketserver.TCPServer(('', HTTP_PORT), Handler) as httpd:
        httpd.allow_reuse_address = True
        httpd.serve_forever()


def main(args=None):
    rclpy.init(args=args)
    node = WebTeleop()

    # HTTP server thread (serves the HTML page)
    t_http = threading.Thread(target=_run_http, daemon=True)
    t_http.start()

    # WebSocket server (asyncio loop in its own thread)
    async def handler(ws):
        async def push_vel():
            while True:
                lin, ang = node.get_vel()
                try:
                    await ws.send(json.dumps({'lin': lin, 'ang': ang}))
                except Exception:
                    break
                await asyncio.sleep(0.05)

        push_task = asyncio.create_task(push_vel())
        try:
            async for msg in ws:
                data = json.loads(msg)
                if data['type'] == 'down':
                    node.key_down(data['key'])
                elif data['type'] == 'up':
                    node.key_up(data['key'])
        except Exception:
            pass
        finally:
            node.key_up('w'); node.key_up('s')
            node.key_up('a'); node.key_up('d')
            push_task.cancel()

    async def ws_main():
        async with ws_serve(handler, '0.0.0.0', WS_PORT):
            await asyncio.get_event_loop().create_future()  # run forever

    def run_ws():
        asyncio.run(ws_main())

    t_ws = threading.Thread(target=run_ws, daemon=True)
    t_ws.start()

    # Get the actual outbound IP (not 127.0.0.1)
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
        s.close()
    except Exception:
        ip = '<jetson-ip>'

    print(f'\nWeb teleop running.')
    print(f'  Open in browser:  http://{ip}:{HTTP_PORT}')
    print(f'  WebSocket on:     ws://{ip}:{WS_PORT}')
    print(f'\nPress Ctrl+C to quit.\n')

    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.stop()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
