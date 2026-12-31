"""v0.1.21 仅使用临时目录、模拟时钟和本地响应。"""
import time,unittest
from unittest.mock import patch
import test_rss_v019 as old
from test_rss_v012 import p,s
import reconcile as r


class Changes(unittest.TestCase):
    setUp=old.Chain.setUp
    seed=old.Chain.seed

    def test_delete_page(self):
        self.seed(3)
        key=next(iter(r.tasks(self.ctx)))
        data=dict(op="delete",ids=[key],mode="keep")
        def call():return p.handle_page_action("task_change",data,self.ctx)
        with patch.object(p,"dashboard",side_effect=AssertionError),patch.object(p,"save_state",side_effect=AssertionError):
            data.update(token=call()["token"],confirmed=True,stopTracking=True,view=dict(limit=10))
            result=call()
            self.assertEqual(result["page"]["count"],2)
            self.assertNotIn(key,r.tasks(self.ctx))
            self.assertIn("problem",call())


    def test_migration(self):
        path=p.Path(self.ctx["data_dir"])/"subscriptions.json"
        path.write_text(p.json.dumps(dict(history=[],sources={},checks={},policy=dict(mode="fill",base=[True,True]))))
        cfg=self.ctx["params"]=dict(active=True,auto_fill=True,fill_gaps=True,upgrade=True)
        x=p.effective(cfg,self.ctx)
        self.assertTrue(x["_review"])
        self.assertFalse(p.auto_fill(dict(fill_override=True),x,1))
        self.assertFalse(p.allow_upgrade(dict(upgrade=True),x,1,{1}))
        self.assertTrue(p.effective(cfg,self.ctx,dict())["auto_fill"])
        self.assertFalse(p.defaults()["fill_gaps"] or p.defaults()["upgrade"])


if __name__=="__main__":unittest.main()
