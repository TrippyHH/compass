"""只做离线结构/解析测试，不调用任何供应商 API。"""
import argparse
import io
import json
import os
from pathlib import Path
from email.message import Message
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import decision_compare as d

class ExampleTests(unittest.TestCase):
    def test_all_requests_share_state(self):
        payloads = {p:d.load_payload(p,None,None,False) for p in d.PROVIDERS}
        state = payloads['jev']['state']
        self.assertEqual(state, payloads['microsoft']['state'])
        self.assertEqual(state, payloads['perplexity']['state'])
        self.assertEqual(state, payloads['openai']['input'][0]['content'][0]['data'])
    def test_all_illustrative_responses_parse(self):
        for provider in d.PROVIDERS:
            payload=d.load_payload(provider,None,None,False)
            response=json.loads((d.HERE/f'{provider}.response.illustrative.json').read_text())
            result=d.normalize(provider,payload,response)
            self.assertEqual(len(result),3)
            self.assertEqual(result[1]['value'],'billing')
    def test_typed_choice_preserves_boolean(self):
        response={'answers':[{'type':'choice','name':'q','choice':True,'confidence':.5,
                             'probabilities':[{'value':True,'probability':.7},{'value':'true','probability':.3}]}]}
        result=d.normalize('openai',{'questions':[{'name':'q'}]},response)
        self.assertIs(result[0]['value'],True)
        self.assertEqual(result[0]['raw_answer']['probabilities'][1]['value'],'true')
    def test_refusal_is_not_false(self):
        result=d.normalize('openai',{'questions':[{}]}, {'answers':[{'type':'refusal','name':None}]})
        self.assertEqual(result[0]['type'],'refusal')
        self.assertIsNone(result[0]['value'])
    def test_answer_set_mismatch_fails(self):
        with self.assertRaises(ValueError):
            d.normalize('jev',{'questions':{'q':{}}},{'answers':{}})
    def test_unknown_answer_type_fails(self):
        with self.assertRaises(ValueError):
            d.normalize('jev',{'questions':{'q':{}}},{'answers':{'q':{'type':'unexpected'}}})
    def test_confidence_formula_difference(self):
        probs=[.05,.15,.8]; mode=2
        spread=sum(p*abs(i-mode) for i,p in enumerate(probs))
        b_jev=sum(abs(i-1) for i in range(3))/3
        b_pplx=sum(abs(i-mode) for i in range(3))/3
        self.assertAlmostEqual(sum(i*p for i,p in enumerate(probs)),1.75)
        self.assertAlmostEqual(1-spread/b_jev,.625)
        self.assertAlmostEqual(1-spread/b_pplx,.75)
    def test_dryrun_auth_redacted(self):
        with patch.dict(os.environ,{'OPENAI_API_KEY':'DO_NOT_PRINT'}):
            self.assertNotIn('DO_NOT_PRINT',json.dumps(d.headers_for('openai',False)))
    def test_foundry_project_endpoint_rejected(self):
        with patch.dict(os.environ,{'FOUNDRY_RESOURCE_ENDPOINT':'https://demo.services.ai.azure.com/api/projects/p'}):
            with self.assertRaises(ValueError):d.endpoint_for('microsoft',True)
    def test_redirect_never_followed(self):
        self.assertIsNone(d.NoRedirect().redirect_request(None,None,302,'',{},'https://evil.example'))
    def test_http_error_raw_body_preserved_and_no_secret_logged(self):
        headers=Message(); headers['Content-Type']='text/html'; headers['Retry-After']='5'
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'PERPLEXITY_API_KEY':'SECRET'}):
            args=argparse.Namespace(execute=True,request=None,model=None,output=Path(tmp),timeout=2)
            err=HTTPError('https://api.perplexity.ai/v1/decisions',504,'timeout',headers,io.BytesIO(b'<h1>timeout</h1>'))
            with patch('decision_compare.build_opener') as mock:
                mock.return_value.open.side_effect=err
                self.assertFalse(d.call('perplexity',args))
            folder=next(Path(tmp).iterdir())
            self.assertEqual((folder/'response.body').read_bytes(),b'<h1>timeout</h1>')
            meta=(folder/'metadata.json').read_text()
            self.assertNotIn('SECRET',meta)
            self.assertEqual(json.loads(meta)['status'],504)

if __name__=='__main__':unittest.main()
