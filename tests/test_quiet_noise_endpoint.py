"""Authentication/routing smoke tests for the quiet-input endpoint, no instruments."""
import http.client
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest.mock import patch
import json
from scope_bridge import BridgeState, ScopeBridgeHandler

class QuietNoiseEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory()
        self.bridge=BridgeState('127.0.0.1',5025,1000,['http://localhost:8000'],'test-secret',Path(self.temporary.name)/'runs')
        handler=type('QuietTestHandler',(ScopeBridgeHandler,),{'bridge':self.bridge})
        self.server=ThreadingHTTPServer(('127.0.0.1',0),handler)
        self.server.daemon_threads=True
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join(2);self.temporary.cleanup()
    def connect(self,key='test-secret',origin='http://localhost:8000'):
        stream=socket.create_connection(self.server.server_address,timeout=2)
        reader=stream.makefile('rb')
        stream.sendall((f'GET /quiet-noise?key={key} HTTP/1.1\r\nHost: localhost\r\nOrigin: {origin}\r\n'
            'Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n').encode('ascii'))
        status=reader.readline().decode('ascii')
        while reader.readline() not in (b'\r\n',b''):pass
        return stream,reader,status
    def test_wrong_origin_or_key_never_dispatches_backend(self):
        with patch('scope_bridge.serve_quiet_noise') as serve:
            for key,origin,expected in [('', 'http://localhost:8000','401'),('test-secret','https://untrusted.example','403')]:
                stream,reader,status=self.connect(key,origin)
                try:self.assertIn(expected,status)
                finally:reader.close();stream.close()
            serve.assert_not_called()
    def test_authenticated_endpoint_dispatches_and_does_not_subscribe_preview(self):
        def respond(client,bridge,scope,build):
            self.assertIs(bridge,self.bridge)
            client.send_json({'type':'quiet-noise','state':'test-ready','build':build})
            client.close()
        with patch('scope_bridge.serve_quiet_noise',side_effect=respond) as serve:
            stream,reader,status=self.connect()
            try:
                self.assertIn('101',status)
                opcode,length=reader.read(2)
                if length==126:length=struct.unpack('!H',reader.read(2))[0]
                if length==127:length=struct.unpack('!Q',reader.read(8))[0]
                value=json.loads(reader.read(length))
                self.assertEqual(opcode,0x81);self.assertEqual(value['state'],'test-ready')
            finally:reader.close();stream.close()
            serve.assert_called_once()
            self.assertFalse(self.bridge.clients)
    def test_health_advertises_capability(self):
        connection=http.client.HTTPConnection(*self.server.server_address,timeout=2)
        try:
            with patch('scope_bridge.storage_health',return_value={}):
                connection.request('GET','/health?key=test-secret')
                response=connection.getresponse();data=json.loads(response.read())
            self.assertEqual(response.status,200)
            self.assertTrue(data['quietNoiseSupported'])
            self.assertTrue(data['quietNoiseVoutSupported'])
            self.assertTrue(data['quietNoiseSmallSignalSupported'])
            self.assertTrue(data['quietNoiseWorkingSupported'])
        finally:connection.close()
if __name__=='__main__':unittest.main()
