import tempfile,unittest,time,json
from pathlib import Path
from decimal import Decimal
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from agent_matrix import usage,spaces,db
from agent_matrix.models import Config
from agent_matrix.engines import ClaudeRun,CodexRun
class UsageTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.root.mkdir(exist_ok=True)
  spaces.for_login(self.root,'https://example.invalid','one')
 def test_codex_resume_costs_only_the_increment_in_range(self):
  base=time.time()-1000
  for rid,sid,at,input_count in [('a','one',1,120),('b','two',2,30),('c','one',3,200),('d','one',4,None)]:
   usage.write(self.root,rid,{'conversation':sid,'source':'codex_cli','ended':base+at,
               'tokens':{'input':input_count},'complete':input_count is not None})
  self.assertEqual(usage.report(self.root,start=base,end=base+5)['totals']['input'],230)
  self.assertEqual(usage.report(self.root,start=base+3,end=base+5)['totals']['input'],80)
  self.assertIsNone(usage.report(self.root,start=base+4,end=base+5)['totals']['input'])
 def test_snapshot_dedup_integer_precision_owner_and_no_prompt(self):
  n=2**54+17;data={'ended':time.time(),'feature':'chat','tokens':{'input':n,'output':12},'complete':True,'money':[],'prompt':'SECRET','api_key':'SECRET'}
  with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(lambda _:usage.write(self.root,'r',data,'same'),range(8)))
  usage.write(self.root,'r',{**data,'tokens':{'input':n+3,'output':20}},'final')
  report=usage.report(self.root);self.assertEqual(report['requests'],1);self.assertEqual(report['totals']['input'],n+3)
  self.assertNotIn('SECRET',json.dumps(report));self.assertIsNone(report['totals']['embedding'])
  with patch.object(usage,'owner',return_value=spaces.key('https://example.invalid','two')):self.assertEqual(usage.report(self.root)['requests'],0,'another account sees none of it')
 def test_claude_partial_final_cache_reference_not_bill(self):
  r=usage.attach(ClaudeRun(Config(),self.root),self.root,'事项执行',task='1');m=usage.RunMeter(r)
  partial={'type':'assistant','message':{'id':'msg','model':'claude-real','usage':{'input_tokens':10,'output_tokens':2,'cache_creation_input_tokens':5}}}
  m.event(partial);m.event(partial)
  self.assertEqual(usage.report(self.root)['totals']['input'],10)
  final={'type':'result','usage':{'input_tokens':20,'output_tokens':4,'cache_read_input_tokens':8,'cache_creation_input_tokens':5},'total_cost_usd':0.12345}
  m.event(final);m.event(final);r.returncode=0;m.finish();report=usage.report(self.root)
  self.assertEqual(report['totals']['input'],20);self.assertEqual(report['totals']['cache_write'],5);self.assertEqual(report['complete_requests'],1)
  self.assertEqual(report['costs'][0],{'currency':'USD','kind':'model_reference','amount':'0.12345'})
 def test_failed_cancelled_and_missing_usage_counted_not_zero(self):
  r=usage.attach(CodexRun(Config(),self.root),self.root,'配置测试');m=usage.RunMeter(r);r.returncode=1;m.finish()
  report=usage.report(self.root);self.assertIsNone(report['totals']['input']);self.assertEqual(report['incomplete_requests'],1)
  m.event({'type':'turn.completed','usage':{'input_tokens':33,'output_tokens':5}});r.stopped=True;m.finish()
  self.assertEqual(usage.report(self.root)['totals']['input'],33);self.assertEqual(usage.report(self.root)['rows'][0]['status'],'cancelled')
 def test_rolling_hour_not_rate_and_separate_money_kinds_currencies(self):
  now=time.time()
  usage.write(self.root,'old',{'ended':now-3601,'tokens':{'input':99},'complete':True})
  for rid,currency,kind,amount in [('a','USD','provider_reported','0.1'),('b','CNY','estimate','0.2'),('refund','USD','billed','-0.03')]:
   usage.write(self.root,rid,{'started':now-7200,'ended':now,'tokens':{'input':1,'output':2},'complete':True,'money':[{'currency':currency,'kind':kind,'amount':amount}]})
  report=usage.report(self.root,end=now+1);self.assertEqual(report['requests'],3);self.assertEqual(report['totals']['input'],3);self.assertEqual(len(report['costs']),3)
 def test_custom_price_requires_full_known_fields_and_never_prices_subscription(self):
  usage.set_price(self.root,{'provider':'vendor','model':'m','currency':'USD','effective':'2026-01-01','input':'1.1','output':'2.2','cache_read':'0.1','cache_write':'1.2'})
  receipt={'provider':'vendor','model':'m','plan':'API','ended':time.time(),'source':'anthropic_cli','tokens':{'input':1000000,'output':1000000,'cache_read':0,'cache_write':0}}
  self.assertEqual(Decimal(usage.estimate(self.root,receipt)[0]['amount']),Decimal('3.3'))
  self.assertEqual(usage.estimate(self.root,{**receipt,'plan':'订阅套餐'}),[])
  self.assertEqual(usage.estimate(self.root,{**receipt,'tokens':{'input':2,'output':3}}),[])
 def test_backfill_only_bound_sessions_and_idempotent(self):
  from agent_matrix import jobstore
  c=jobstore._db(self.root)
  with c:c.execute("INSERT INTO jobs(id,kind,title,status,created,updated,session,session_engine) VALUES('job','item','private title','done',?,?,'sid','claude')",('2026-11-29T10:00:00+08:00',)*2)
  c.close();home=self.root/'home';file=home/'.claude/projects/project/sid.jsonl';file.parent.mkdir(parents=True)
  file.write_text(json.dumps({'type':'assistant','timestamp':'2026-11-29T10:01:00+08:00','message':{'id':'m','model':'x','usage':{'input_tokens':40,'output_tokens':3},'content':'PRIVATE PROMPT'}})+'\n')
  with patch('pathlib.Path.home',return_value=home):usage.backfill(self.root);usage.backfill(self.root)
  self.assertEqual(len(usage.latest(self.root,usage.owner(self.root))),1);self.assertNotIn('PRIVATE PROMPT',json.dumps(usage.latest(self.root,usage.owner(self.root))))
