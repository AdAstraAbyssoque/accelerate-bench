"""Serialized public evaluator for complete Fluidity source submissions."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from socketserver import ThreadingMixIn
import tempfile
import time
import threading
from application_judge import evaluate

ACTIVE=threading.Lock(); CONNECTIONS=threading.BoundedSemaphore(8); MAX_ARCHIVE=192*1024**2


SUBMISSION_DIR = Path("/tmp/public-submissions")
SUBMISSION_DIR.mkdir(exist_ok=True)


def save_submission(data: bytes) -> Path:
    archive = SUBMISSION_DIR / ("%d.tar.gz" % (time.time() * 1e9))
    archive.write_bytes(data)
    return archive


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads=True
    def process_request(self,request,address):
        if not CONNECTIONS.acquire(blocking=False):request.close();return
        super().process_request(request,address)
    def process_request_thread(self,request,address):
        try:super().process_request_thread(request,address)
        finally:CONNECTIONS.release()


class Handler(BaseHTTPRequestHandler):
    def setup(self):super().setup();self.connection.settimeout(3600)
    def log_message(self,*args):pass
    def respond(self,status,value):
        body=json.dumps(value).encode();self.send_response(status)
        self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)))
        self.end_headers();self.wfile.write(body)
    def do_GET(self):self.respond(200 if self.path=='/health' else 404,{'ready':self.path=='/health'})
    def do_POST(self):
        if self.path!='/submit':self.respond(404,{'correct':False});return
        if not ACTIVE.acquire(blocking=False):self.respond(429,{'correct':False,'failure_reason':'public_judge_busy'});return
        try:
            length=int(self.headers.get('Content-Length','-1'))
            if not 0<length<=MAX_ARCHIVE or self.headers.get('Transfer-Encoding'):raise ValueError()
            data=self.rfile.read(length)
            if len(data)!=length:raise ValueError()
            with tempfile.TemporaryDirectory(prefix='fluidity-public-upload-') as temporary:
                archive=Path(temporary)/'submission.tar.gz';archive.write_bytes(data); save_submission(data)
                result=evaluate(Path('/opt/judge'),archive,Path('/opt/fluidity-build'),private=False,archive=True)
            response={k:result[k] for k in ('correct','runtime_seconds','baseline_seconds','speedup',
                      'deterministic_replay_passed','application_cases','legacy_regressions') if k in result}
            response['public_correctness_reward']=float(result['correct'])
            if not result['correct']:response['failure_reason']=result.get('failure_reason','public_evaluation_failed')[:256]
            self.respond(200,response)
        except Exception:self.respond(400,{'correct':False,'failure_reason':'request_or_archive_rejected'})
        finally:ACTIVE.release()


if __name__=='__main__':Server(('0.0.0.0',8080),Handler).serve_forever()
