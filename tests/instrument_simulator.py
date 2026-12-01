"""Offline browser -> real bridge -> local TCP/SCPI test fixture."""

import json
import base64
import hashlib
import re
import socket
import socketserver
import sys
import threading
import tempfile
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scope_bridge import BridgeState, ScopeBridgeHandler
from scope_bridge import WebSocketClient, WS_GUID


class Simulator:
    def __init__(self):
        self.lock = threading.RLock()
        self.commands = []
        self.supply = {1: {'voltage': 3.3, 'current': 0.1}, 2: {'voltage': 1.8, 'current': 0.05}}
        self.supply_measurement = {1: {'voltage': 3.28, 'current': 0.08}, 2: {'voltage': 1.79, 'current': 0.04}}
        self.scope = {channel: {'scale': 0.1, 'offset': 0.0} for channel in range(1, 5)}
        self.timebase = 0.001
        self.status = 4
        self.output = {1: True, 2: False, 3: True}
        self.fault = ''
        self.identity = 'supply'
        self.trigger_status = 'RUN'
        self.enabled_channels = [1, 2]
        self.memory_depth = 25003
        self.screen_jpeg = b'\xff\xd8\xff\xe0OFFLINE-TEST-JPEG\xff\xd9'
        self.waveform = {'SOURCE': 'CHAN1', 'MODE': 'NORM', 'FORMAT': 'BYTE', 'START': '1', 'STOP': '1000', 'POINTS': '1000'}

    def execute(self, command, identity=None):
        upper = command.upper()
        with self.lock:
            self.commands.append(command)
            if self.fault == 'disconnect':
                self.fault = ''
                return None, True
            if self.fault == 'malformed' and upper.endswith('?'):
                self.fault = ''
                return 'invalid-value', False
            if upper == '*IDN?':
                if (identity or self.identity) == 'scope':
                    return 'RIGOL TECHNOLOGIES,MHO5054,OFFLINE-SIMULATOR,1.0', False
                return 'Siglent Technologies,SPD3303X,OFFLINE-SIMULATOR,1.0,V3.0', False
            if upper == ':TRIGGER:STATUS?':
                return self.trigger_status, False
            if upper == ':STOP':
                if self.fault != 'ignore-stop':
                    self.trigger_status = 'STOP'
                return None, False
            if upper == ':RUN':
                if self.fault != 'ignore-run':
                    self.trigger_status = 'RUN'
                return None, False
            if upper == ':SINGLE':
                self.trigger_status = 'STOP' if self.fault == 'instant-single' else 'WAIT'
                return None, False
            if upper == ':TRIGGER:SWEEP?':
                return ('AUTO' if self.fault == 'reject-single' else 'SING'), False
            match = re.fullmatch(r':CHANNEL([1-4]):DISPLAY\?', upper)
            if match:
                return ('1' if int(match[1]) in self.enabled_channels else '0'), False
            if upper == ':DISPLAY:DATA? JPG':
                return self.screen_jpeg, False
            if upper == ':ACQUIRE:MDEPTH?':
                if self.fault == 'unknown-depth':
                    return 'AUTO', False
                return str(self.memory_depth), False
            if upper.startswith(':ACQUIRE:MDEPTH '):
                if self.fault != 'reject-depth':
                    self.memory_depth = int(command.split(' ', 1)[1])
                return None, False
            if upper == ':ACQUIRE:SRATE?':
                return '1e6', False
            if upper == ':ACQUIRE:TYPE?':
                return 'NORM', False
            if upper == ':WAVEFORM:PREAMBLE?':
                if self.fault == 'bad-preamble':
                    self.fault = ''
                    return '2,0,nan', False
                mode = 2 if self.waveform['MODE'] == 'RAW' else 0
                if self.fault == 'truncated-preamble':
                    return '2,2,1000,1,1e-6,-4e-6,0,0.01,0,0', False
                return f'2,{mode},{self.waveform["POINTS"]},1,1e-6,-4e-6,0,0.01,0,0', False
            if upper == ':WAVEFORM:DATA?':
                if self.fault == 'incomplete-waveform':
                    return b'1,2', False
                channel = int(self.waveform['SOURCE'][-1])
                start, stop = int(self.waveform['START']), int(self.waveform['STOP'])
                if self.fault == 'disconnect-mid-capture' and start > 1:
                    return None, True
                if self.fault == 'disconnect-once' and start > 1:
                    self.fault = ''
                    return None, True
                if self.fault == 'short-later-chunk' and start > 1:
                    return b'1,2', False
                if self.fault == 'short-once' and start > 1:
                    self.fault = ''
                    return b'1,2', False
                if self.fault == 'resume-mid-capture' and start > 1:
                    self.trigger_status = 'RUN'
                    self.fault = ''
                return ','.join(f'{channel * 0.01 * (index - 3):.9E}' for index in range(start - 1, stop)).encode(), False
            match = re.fullmatch(r':WAVEFORM:(SOURCE|MODE|FORMAT|START|STOP|POINTS)(\?| (.+))', upper)
            if match:
                if match[2] == '?':
                    if self.fault == 'wrong-range' and match[1] == 'START':
                        return '2', False
                    if match[1] == 'POINTS':
                        return str(int(self.waveform['STOP']) - int(self.waveform['START']) + 1), False
                    return self.waveform[match[1]], False
                aliases = {'NORMAL': 'NORM', 'ASCII': 'ASC', 'CHANNEL1': 'CHAN1', 'CHANNEL2': 'CHAN2', 'CHANNEL3': 'CHAN3', 'CHANNEL4': 'CHAN4'}
                value = aliases.get(match[3], match[3])
                if self.fault == 'reject-points' and match[1] == 'POINTS':
                    value = '1000'
                if self.fault == 'reject-raw' and match[1] == 'MODE' and value == 'RAW':
                    value = 'NORM'
                # MHO5054 firmware keeps an invalid former RAW window after
                # shrinking acquisition memory and ignores range writes until
                # the readout mode changes. Model the observed real behavior.
                if (match[1] in ('START', 'STOP', 'POINTS')
                        and self.waveform['MODE'] == 'RAW'
                        and int(self.waveform['START']) > self.memory_depth):
                    return None, False
                if match[1] == 'MODE' and value != self.waveform['MODE']:
                    count = self.memory_depth if value == 'RAW' else min(1000, self.memory_depth)
                    self.waveform.update(START='1', STOP=str(count), POINTS=str(count))
                self.waveform[match[1]] = value
                return None, False
            if upper == 'SYSTEM:STATUS?':
                if self.fault == 'bad-supply-status':
                    return 'invalid', False
                status = (self.status & ~0x30) | (int(self.output[1]) << 4) | (int(self.output[2]) << 5)
                return hex(status), False
            match = re.fullmatch(r'MEASURE:(VOLTAGE|CURRENT)\? CH([12])', upper)
            if match:
                channel, key = int(match[2]), match[1].lower()
                return f'{self.supply_measurement[channel][key]:.6f}', False
            match = re.fullmatch(r'TIMER CH([12]),OFF', upper)
            if match:
                self.status &= ~(1 << (int(match[1]) + 5))
                return None, False
            match = re.fullmatch(r'OUTPUT CH([123]),(ON|OFF)', upper)
            if match:
                channel = int(match[1])
                if self.fault == 'reject-output':
                    return None, False
                self.output[channel] = match[2] == 'ON'
                if self.fault == 'drop-after-output':
                    self.fault = ''
                    return None, True
                return None, False
            match = re.fullmatch(r'CH([12]):(VOLTAGE|CURRENT)(\?| (.+))', upper)
            if match:
                channel = int(match[1])
                key = match[2].lower()
                if match[3] == '?':
                    return f'{self.supply[channel][key]:.6f}', False
                value = float(match[4])
                if key == 'current' and self.fault == 'reject-current':
                    self.fault = ''
                    return None, False
                if key == 'voltage' and self.fault == 'drop-after-current':
                    self.fault = ''
                    return None, True
                if self.fault == 'round' and key == 'voltage':
                    value = round(value, 2)
                    self.fault = ''
                self.supply[channel][key] = value
                return None, False
            match = re.fullmatch(r':CHANNEL([1-4]):(SCALE|OFFSET)(\?| (.+))', upper)
            if match:
                channel, key = int(match[1]), match[2].lower()
                if match[3] == '?':
                    return f'{self.scope[channel][key]:.9E}', False
                self.scope[channel][key] = float(match[4])
                return None, False
            if upper == ':TIMEBASE:MAIN:SCALE?':
                return f'{self.timebase:.9E}', False
            if upper.startswith(':TIMEBASE:MAIN:SCALE '):
                self.timebase = float(command.split(' ', 1)[1])
                return None, False
            if upper == '*OPC?':
                return '1', False
            raise ValueError(f'Unexpected instrument command: {command}')

    def snapshot(self):
        with self.lock:
            return {
                'commands': list(self.commands), 'supply': self.supply, 'scope': self.scope,
                'timebase': self.timebase, 'output': self.output, 'status': self.status,
                'triggerStatus': self.trigger_status, 'waveformReadout': self.waveform,
                'memoryDepth': self.memory_depth,
            }


simulator = Simulator()


class ScpiHandler(socketserver.StreamRequestHandler):
    instrument_identity = None

    def handle(self):
        self.connection.settimeout(5)
        try:
            while line := self.rfile.readline(4096):
                response, close = simulator.execute(line.decode('ascii').strip(), self.instrument_identity)
                if close:
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                if response is not None:
                    # Real reads must handle blank lines, scientific notation, and TCP splits.
                    if isinstance(response, bytes):
                        length = str(len(response)).encode('ascii')
                        encoded = b'\r\n#' + str(len(length)).encode('ascii') + length + response + b'\r\n'
                    else:
                        encoded = ('\r\n' + response + '\r\n').encode('ascii')
                    self.connection.sendall(encoded[:3])
                    time.sleep(0.002)
                    self.connection.sendall(encoded[3:])
        except (OSError, ValueError):
            return


class ScpiServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class GeneratorSimulator:
    """DG4000 command grammar: a bare FUNC:RAMP never selects a waveform."""

    def __init__(self):
        self.lock = threading.RLock()
        self.commands = []
        self.fault = ''
        self.channels = {number: {'shape': 'SIN', 'amplitude': 1.0, 'frequency': 1000.0, 'offset': 0.0,
                                  'output': 'OFF', 'load': 'INF', 'symmetry': 20.0, 'duty': 50.0}
                         for number in (1, 2)}

    def execute(self, command):
        upper = command.upper()
        with self.lock:
            self.commands.append(command)
            if upper == '*IDN?':
                if self.fault == 'snapshot-error':
                    return 'invalid-device'
                return 'RIGOL TECHNOLOGIES,DG4102,OFFLINE-GENERATOR,1.0'
            if upper == '*OPC?':
                return '1'
            source = re.fullmatch(r':SOURCE([12]):(.+)', upper)
            output = re.fullmatch(r':OUTPUT([12]):(LOAD|STATE)(\?| (.+))', upper)
            if output:
                settings = self.channels[int(output[1])]
                key = 'output' if output[2] == 'STATE' else 'load'
                if output[3] == '?':
                    return settings[key]
                settings[key] = 'INF' if output[4] == 'INFINITY' else output[4]
                return None
            if source:
                settings = self.channels[int(source[1])]
                expression = source[2]
                if expression == 'FUNCTION:SHAPE?':
                    return settings['shape']
                if expression.startswith('FUNCTION:SHAPE '):
                    if self.fault != 'reject-shape':
                        settings['shape'] = {'RAMP': 'RAMP', 'SINUSOID': 'SIN', 'SQUARE': 'SQU', 'PULSE': 'PULS'}[expression.split(' ', 1)[1]]
                    return None
                if expression == 'VOLTAGE:UNIT VPP':
                    return None
                if expression == 'VOLTAGE:UNIT?':
                    return 'VPP'
                for field, key in [('VOLTAGE', 'amplitude'), ('VOLTAGE:OFFSET', 'offset'), ('FREQUENCY', 'frequency'),
                                   ('FUNCTION:RAMP:SYMMETRY', 'symmetry'), ('FUNCTION:SQUARE:DCYCLE', 'duty'), ('PULSE:DCYCLE', 'duty')]:
                    if expression == field + '?':
                        return f'{settings[key]:.9E}'
                    if expression.startswith(field + ' '):
                        if self.fault != 'reject-symmetry' or key != 'symmetry':
                            settings[key] = float(expression.split(' ', 1)[1])
                        return None
            # Invalid write commands are ignored, preserving the previous SIN.
            if not upper.endswith('?'):
                return None
            raise ValueError(f'Unknown generator query: {command}')

    def snapshot(self):
        with self.lock:
            return {'commands': list(self.commands), 'channels': self.channels}


generator_simulator = GeneratorSimulator()
video_metrics = {'connections': 0, 'active': 0, 'pongs': 0, 'heartbeats': 0}
video_clients = set()
video_lock = threading.Lock()


class VideoHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        accept = base64.b64encode(hashlib.sha1((self.headers['Sec-WebSocket-Key'] + WS_GUID).encode()).digest()).decode()
        self.send_response(101, 'Switching Protocols')
        self.send_header('Upgrade', 'websocket')
        self.send_header('Connection', 'Upgrade')
        self.send_header('Sec-WebSocket-Accept', accept)
        self.end_headers()
        client = WebSocketClient(self.connection, self.rfile, self.wfile)
        with video_lock:
            video_clients.add(client)
            video_metrics['connections'] += 1
            video_metrics['active'] += 1
        try:
            client.send_frame(9, b'instrument-ping')
            while True:
                opcode, payload = client.read_frame()
                if opcode == 8:
                    break
                if opcode == 9:
                    with video_lock:
                        video_metrics['heartbeats'] += 1
                    client.send_frame(10, payload)
                elif opcode == 10 and payload == b'instrument-ping':
                    with video_lock:
                        video_metrics['pongs'] += 1
        except (OSError, EOFError, ValueError):
            pass
        finally:
            with video_lock:
                video_clients.discard(client)
                video_metrics['active'] -= 1
            self.close_connection = True
            client.close()


class GeneratorHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(10)
        try:
            while line := self.rfile.readline(4096):
                response = generator_simulator.execute(line.decode('ascii').strip())
                if response is not None:
                    self.connection.sendall(('\r\n' + response + '\r\n').encode('ascii'))
        except (OSError, ValueError):
            return


class PageHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        if self.path == '/__video':
            with video_lock:
                body = json.dumps(video_metrics).encode()
        elif self.path == '/__generator':
            body = json.dumps(generator_simulator.snapshot()).encode()
        elif self.path == '/__simulation':
            body = json.dumps(simulator.snapshot()).encode()
        else:
            return super().do_GET()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == '/__video':
            self.rfile.read(int(self.headers.get('Content-Length', 0)))
            with video_lock:
                clients = list(video_clients)
            for client in clients:
                client.close()
            self.send_response(204)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if self.path == '/__generator':
            command = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
            with generator_simulator.lock:
                generator_simulator.fault = command.get('fault', '')
                if command.get('reset'):
                    for settings in generator_simulator.channels.values():
                        settings.update(shape='SIN', output='OFF', symmetry=20.0)
            self.send_response(204)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if self.path != '/__simulation':
            self.send_error(404)
            return
        command = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
        with simulator.lock:
            if 'fault' in command:
                simulator.fault = command['fault']
            if 'status' in command:
                simulator.status = int(command['status'])
            if 'identity' in command:
                simulator.identity = command['identity']
            if 'triggerStatus' in command:
                simulator.trigger_status = command['triggerStatus']
            if 'enabledChannels' in command:
                simulator.enabled_channels = command['enabledChannels']
            if 'memoryDepth' in command:
                simulator.memory_depth = command['memoryDepth']
            if 'waveformReadout' in command:
                simulator.waveform.update(command['waveformReadout'])
            if 'screenJpeg' in command:
                simulator.screen_jpeg = base64.b64decode(command['screenJpeg'])
            if 'output' in command:
                simulator.output.update({int(key): value for key, value in command['output'].items()})
        self.send_response(204)
        self.send_header('Content-Length', '0')
        self.end_headers()


def main():
    # Never connect to lab equipment. Refuse if the local fixture port is occupied.
    try:
        scpi = ScpiServer(('127.0.0.1', 5025), ScpiHandler)
    except OSError as error:
        raise SystemExit(f'Offline fixture needs free local TCP port 5025: {error}')
    try:
        generator_server = ScpiServer(('127.0.0.1', 5555), GeneratorHandler)
    except OSError as error:
        scpi.server_close()
        raise SystemExit(f'Offline fixture needs free local TCP port 5555: {error}')
    supply_handler = type('SupplyHandler', (ScpiHandler,), {'instrument_identity': 'supply'})
    supply_server = ScpiServer(('127.0.0.2', 5025), supply_handler)
    video_server = ThreadingHTTPServer(('127.0.0.1', 9001), VideoHandler)
    video_server.daemon_threads = True
    temporary = tempfile.TemporaryDirectory(prefix='asc-capture-tests-')
    runs_directory = Path(temporary.name) / 'runs'
    runs_directory.mkdir()
    bridge_state = BridgeState('127.0.0.1', 5025, 1000, [], 'offline-test-key', runs_directory)
    bridge_handler = type('OfflineBridgeHandler', (ScopeBridgeHandler,), {'bridge': bridge_state})
    bridge = ThreadingHTTPServer(('127.0.0.1', 0), bridge_handler)
    bridge.daemon_threads = True
    pages = ThreadingHTTPServer(('127.0.0.1', 0), partial(PageHandler, directory=str(Path(__file__).resolve().parents[1])))
    for server in (scpi, generator_server, supply_server, video_server, bridge, pages):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    print(json.dumps({'page': f'http://127.0.0.1:{pages.server_port}', 'bridge': f'ws://127.0.0.1:{bridge.server_port}', 'runsDirectory': str(runs_directory)}), flush=True)
    try:
        sys.stdin.read()
    finally:
        bridge_state.stopping.set()
        for server in (pages, bridge, generator_server, supply_server, video_server, scpi):
            server.shutdown()
            server.server_close()
        temporary.cleanup()


if __name__ == '__main__':
    main()
