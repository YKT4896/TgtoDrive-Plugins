"""v0.2.0 本地测试：追更记录、缺集提前补查、完结判定、等待落地、存放路径。

只用临时目录与模拟数据，不访问真实网络或网盘。
运行：python -B -X utf8 test_rss_v0200.py src
"""
import sys, time, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(sys.argv.pop(1) if len(sys.argv) > 1 else "src").resolve()))
import chase
import plugin as p
import staging

NOW = 1_800_000_000.0


class ChaseLog(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(chase.classify({"result": "transferred"}), "transferred")
        self.assertEqual(chase.classify({"episodes": [3]}), "transferred")
        self.assertEqual(chase.classify({"errors": ["x"], "episodes": [3]}), "attention")
        self.assertEqual(chase.classify({"text": "检查未完成"}), "attention")
        self.assertEqual(chase.classify({"text": "扫描 3 条 · 已受理 1"}), "transferred")
        self.assertEqual(chase.classify({}), "none")
        self.assertEqual(chase.classify("坏数据"), "none")

    def test_append_limit_and_order(self):
        log = []
        for i in range(305):
            log = chase.append_log(log, [chase.make_record(NOW + i, "s", "星海", "none")])
        self.assertEqual(len(log), 300)
        self.assertEqual(log[0]["at"], NOW + 304)
        both = chase.append_log([], [chase.make_record(NOW, "a", "甲", "none"),
                                     chase.make_record(NOW + 1, "b", "乙", "transferred", [2], "RSS")])
        self.assertEqual([r["name"] for r in both], ["乙", "甲"])
        self.assertEqual(both[0]["label"], "已转存")

    def test_old_history_compat(self):
        old = [dict(time="12-31 21:00", text="扫描 3 条", sent=[["星海 - 01"]], errors=[]),
               dict(time="12-31 20:00", text="检查未完成", sent=[], errors=["超时"]), "坏", {}]
        rows = chase.trim(old)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["result"], "transferred")
        self.assertEqual(rows[1]["result"], "attention")
        days = chase.timeline(old, now=NOW)
        self.assertEqual(days[0]["date"], "更早")

    def test_filter_timeline_grouping(self):
        log = chase.append_log([], [
            chase.make_record(NOW - 86400, "a", "甲", "none", source="RSS"),
            chase.make_record(NOW, "a", "甲", "transferred", [3], "资源站"),
            chase.make_record(NOW + 60, "a", "甲", "attention", note="限流"),
            chase.make_record(NOW + 120, "b", "乙", "none", source="RSS"),
        ])
        self.assertEqual(chase.counts(log), dict(all=4, transferred=1, attention=1, none=2))
        self.assertEqual(len(chase.filter_log(log, "已转存")), 1)
        self.assertEqual(len(chase.filter_log(log, "需关注")), 1)
        self.assertEqual(len(chase.filter_log(log, "乱填")), 4)
        days = chase.timeline(log, now=NOW + 120)
        self.assertEqual([d["label"] for d in days], ["今天", "昨天"])
        today = {g["name"]: g for g in days[0]["shows"]}
        self.assertFalse(today["甲"]["compact"])
        self.assertTrue(today["乙"]["compact"])
        only = chase.timeline(log, "transferred", now=NOW + 120)
        self.assertEqual(only[0]["shows"][0]["records"][0]["episodes"], [3])


class GapEligibility(unittest.TestCase):
    def show(self, **kw):
        base = dict(verified=True, inventory=[1, 2, 4, 5], missing=[3, 6], total=12)
        base.update(kw)
        return base

    def test_middle_gap_only(self):
        self.assertEqual(chase.middle_gaps([1, 2, 4, 5], [3, 6]), [3])
        self.assertEqual(chase.middle_gaps([5, 7], [1, 6, 8]), [6])
        self.assertEqual(chase.middle_gaps([1], [2]), [])
        verdict = chase.gap_eligibility(self.show(), NOW)
        self.assertTrue(verdict["eligible"])
        self.assertEqual(verdict["gaps"], [3])

    def test_blocked_states(self):
        self.assertEqual(chase.gap_eligibility(self.show(verified=False), NOW)["reason"], "unverified")
        self.assertEqual(chase.gap_eligibility(self.show(stop=True), NOW)["reason"], "paused")
        self.assertEqual(chase.gap_eligibility(self.show(unfollowed=True), NOW)["reason"], "paused")
        done = self.show(ended=True, total=5, inventory=[1, 2, 3, 4, 5], missing=[])
        self.assertEqual(chase.gap_eligibility(done, NOW)["reason"], "finished")
        self.assertEqual(chase.gap_eligibility(self.show(missing=[6]), NOW)["reason"], "no_gap")
        waiting = self.show(waiting_landing=[3])
        self.assertEqual(chase.gap_eligibility(waiting, NOW)["reason"], "no_gap")
        owned = self.show(owned=[3])
        self.assertEqual(chase.gap_eligibility(owned, NOW)["reason"], "no_gap")

    def test_cooldown_same_gap_and_change(self):
        state = {}
        chase.mark_cooldown(state, "a", [3], NOW)
        verdict = chase.gap_eligibility(self.show(), NOW + 600, state["a"])
        self.assertFalse(verdict["eligible"])
        self.assertEqual(verdict["reason"], "cooldown")
        self.assertEqual(verdict["retry_at"], NOW + 1800)
        changed = self.show(inventory=[1, 2, 4, 6], missing=[3, 5])
        self.assertTrue(chase.gap_eligibility(changed, NOW + 600, state["a"])["eligible"])
        self.assertTrue(chase.gap_eligibility(self.show(), NOW + 1800, state["a"])["eligible"])
        chase.mark_cooldown(state, "b", [1], NOW + 8 * 86400)
        self.assertNotIn("a", state)


class LandingAndFinish(unittest.TestCase):
    def test_landing_grace(self):
        sent = {"3": NOW - 3600, "4": NOW - 7200, "5": None, "6": NOW - 60}
        result = chase.landing(sent, [6], NOW)
        self.assertEqual(result["waiting"], [3])
        self.assertEqual(result["overdue"], [4, 5])  # 超宽限与无时间戳旧账都挂回缺口
        self.assertEqual(chase.landing({}, [1], NOW), dict(waiting=[], overdue=[]))

    def test_finish_buffer(self):
        show = dict(total=12, inventory=list(range(1, 13)), last_air_at=NOW - 3600)
        self.assertEqual(chase.finish_state(show, NOW)["state"], "collected_waiting")
        self.assertFalse(chase.finish_state(show, NOW)["can_stop"])
        show["last_air_at"] = NOW - 86400
        self.assertEqual(chase.finish_state(show, NOW)["state"], "finished")
        self.assertTrue(chase.finish_state(show, NOW)["can_stop"])
        del show["last_air_at"]
        unknown = chase.finish_state(show, NOW)
        self.assertEqual(unknown["state"], "finished")  # 未知播出时间不阻拦既有 auto_stop
        self.assertTrue(unknown["air_unknown"])

    def test_finish_date_only_and_resume(self):
        day = time.strftime("%Y-%m-%d", time.gmtime(NOW + 28800))
        show = dict(total=2, inventory=[1, 2], last_air=day)
        self.assertEqual(chase.finish_state(show, NOW)["state"], "collected_waiting")
        grown = dict(total=13, inventory=list(range(1, 13)), chase_finished_total=12)
        self.assertEqual(chase.finish_state(grown, NOW)["state"], "resumed")
        nxt = dict(total=12, inventory=list(range(1, 13)), next_air=["2099-01-01", 13])
        self.assertEqual(chase.finish_state(nxt, NOW)["state"], "tracking")
        self.assertEqual(chase.finish_state(dict(total=0, inventory=[1]), NOW)["state"], "tracking")
        self.assertEqual(chase.finish_state(dict(total=3, inventory=[1, 3]), NOW)["missing"], [2])

    def test_apply_finish_markers(self):
        show = dict(total=2, inventory=[1, 2], stop=True)
        chase.apply_finish(show, NOW)
        self.assertEqual(show["chase_finished_total"], 2)
        self.assertTrue(show["stop"])  # 不触碰手动暂停
        show["total"] = 3
        self.assertEqual(chase.apply_finish(show, NOW)["state"], "resumed")
        self.assertNotIn("chase_finished_total", show)
        show = dict(total=2, inventory=[1, 2], chase_finished_total=2)
        show["inventory"] = [1]
        self.assertEqual(chase.apply_finish(show, NOW)["state"], "resumed")

    def test_card_badges(self):
        badges = chase.card_badges(dict(total=12, inventory=[1, 2, 4], gaps=[3, 5],
                                        waiting_landing=[5]), NOW, next_check=NOW + 3600)
        self.assertEqual(badges["progress_label"], "3/12")
        self.assertEqual(badges["gaps"], [3])
        self.assertEqual(badges["waiting_landing"], [5])
        self.assertIn("缺第 3 集", badges["labels"])
        self.assertIn("等待落地第 5 集", badges["labels"])
        self.assertTrue(any(x.startswith("下次检查") for x in badges["labels"]))
        self.assertEqual(chase.card_badges(dict(inventory=[1]), NOW)["progress_label"], "1/?")
        self.assertEqual(chase.compact_ranges([1, 2, 3, 5, 7, 8]), "1-3, 5, 7-8")


class SavePath(unittest.TestCase):
    def test_resolve_priority_and_legacy(self):
        self.assertIsNone(p.resolve_save_path({}))
        legacy = dict(stage=dict(enabled=True, target=dict(id="9", path="/旧移交", parent="0")))
        got = p.resolve_save_path(legacy)
        self.assertEqual((got["path"], got["rename"], got["scope"]), ("/旧移交", True, "stage"))
        state = dict(legacy, save_path=dict(id="8", path="/未识别", parent="0"))
        got = p.resolve_save_path(state)
        self.assertEqual((got["path"], got["rename"], got["scope"]), ("/未识别", False, "global"))
        show = dict(save_path=dict(id="7", path="/本番", parent="0", rename=True))
        got = p.resolve_save_path(state, show)
        self.assertEqual((got["path"], got["rename"], got["scope"]), ("/本番", True, "show"))
        self.assertTrue(p.stage_active(state))
        self.assertTrue(p.stage_active(dict(series={"a": show})))
        self.assertFalse(p.stage_active({}))
        settings = p.stage_settings(state, show)
        self.assertEqual(settings["target"]["path"], "/本番")
        self.assertTrue(settings["rename"])
        self.assertIsNone(p.stage_settings({}))

    def test_no_rename_delivery_keeps_original_name(self):
        class Disk:
            user_id = 1
            def fs_files(self, params, **kw):
                return dict(state=True, count=1,
                            path=[dict(cid="0", name="root"), dict(cid="2", name="任务")],
                            data=[dict(fid="10", n="[字幕组] 星海 - 03 [1080p].mkv", fc=1)])
        task = dict(cid="2", ep=3, season=1, display="星海", release="星海 - 03",
                    settings=dict(rename=False))
        names = staging.files(Disk(), task)
        self.assertEqual(names, {"10": "[字幕组] 星海 - 03 [1080p].mkv"})
        task = dict(task, settings=dict(rename=True), stem="星海 - S01E03 1080p")
        self.assertEqual(staging.files(Disk(), task), {"10": "星海 - S01E03 1080p.字幕组.mkv"})


class Disk:
    """最小 115 目录桩：1=根下「未识别」，2=「本番目录」。"""
    user_id = 42
    items = {"0": ("", "root"), "1": ("0", "未识别"), "2": ("0", "本番目录")}

    def fs_files(self, params, **kw):
        cid = str(params["cid"])
        path, cur = [], cid
        while cur != "0":
            path.append(dict(cid=cur, name=self.items[cur][1]))
            cur = self.items[cur][0]
        path.append(dict(cid="0", name="root"))
        data = [dict(cid=k, n=v[1], fc=0) for k, v in self.items.items() if v[0] == cid]
        return dict(state=True, path=list(reversed(path)), data=data)


class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ctx = dict(data_dir=self.tmp.name, params={})
        self.params = dict(feeds="", rss_enabled=True, inventory=False, active=True,
                           target="none", shares=[], auto_stop=True, interval="6")

    def test_save_path_action_global_show_clear(self):
        state = dict(sources={}, checks={}, history=[], series={"a": dict(name="星海", season=1, latest=0)})
        with patch.object(p, "drive_client", return_value=Disk()), \
                patch.object(p, "dashboard", side_effect=lambda params, st, ctx: st):
            p.cloud_action("save_path", dict(op="set", scope="global", id="1"), self.ctx, state, self.params)
            self.assertEqual(state["save_path"]["path"], "/未识别")
            self.assertFalse(state["save_path"]["rename"])
            p.cloud_action("save_path", dict(op="set", scope="show", sid="a", id="2", rename=True),
                           self.ctx, state, self.params)
            self.assertEqual(p.resolve_save_path(state, state["series"]["a"])["path"], "/本番目录")
            p.cloud_action("save_path", dict(op="clear", scope="show", sid="a"), self.ctx, state, self.params)
            self.assertEqual(p.resolve_save_path(state, state["series"]["a"])["path"], "/未识别")
            p.cloud_action("save_path", dict(op="clear", scope="global"), self.ctx, state, self.params)
            self.assertIsNone(p.resolve_save_path(state))
            with self.assertRaises(Exception):
                p.cloud_action("save_path", dict(op="set", scope="show", sid="不存在", id="1"),
                               self.ctx, state, self.params)

    def test_dashboard_chase_and_wall_badges(self):
        now = time.time()
        show = dict(name="星海", season=1, latest=5, total=12, tmdb="1",
                    inventory=[1, 2, 4, 5], stock_ok=True, inventory_time=now, synced=now,
                    stock_missing=[3, 6], sent_at={"6": now - 600})
        show["stock_key"] = p.follow.identity(show)
        state = dict(sources={}, checks={}, history=[], series={"a": show},
                     save_path=dict(id="1", path="/未识别", parent="0", rename=False),
                     chase_log=chase.append_log([], [
                         chase.make_record(now, "a", "星海", "transferred", [6], "115网盘"),
                         chase.make_record(now, "b", "乙", "none", source="RSS")]))
        params = dict(self.params, inventory=True)
        view = p.dashboard(params, state, self.ctx, chase_filter="transferred")
        self.assertEqual(view["chaseCounts"]["transferred"], 1)
        self.assertEqual(view["chase"][0]["shows"][0]["name"], "星海")
        self.assertEqual(view["savePath"]["path"], "/未识别")
        card = view["wall"][0]
        self.assertEqual(card["waitingLanding"], [6])
        self.assertEqual(card["chase"]["progress_label"], "4/12")
        self.assertEqual(card["chase"]["gaps"], [3])
        self.assertEqual(card["savePath"]["path"], "/未识别")
        # 超宽限后挂回缺口
        show["sent_at"] = {"6": now - 8000}
        card = p.dashboard(params, state, self.ctx)["wall"][0]
        self.assertEqual(card["waitingLanding"], [])
        self.assertIn(6, card["chaseOverdue"])
        self.assertIn(6, card["gaps"])

    def test_execute_writes_chase_record(self):
        magnet = "magnet:?xt=urn:btih:" + "a" * 40
        def feed(*eps):
            items = "".join(f'<item><title>[字幕组] 星海 - {ep:02d} [1080p]</title>'
                            f'<link>magnet:?xt=urn:btih:{"%040x" % ep}</link></item>' for ep in eps)
            return f'<?xml version="1.0"?><rss><channel><title>订阅</title>{items}</channel></rss>'.encode()
        rss = [feed(1), feed(1, 2)]
        state = dict(sources={}, checks={}, history=[], series={})
        params = dict(self.params, feeds="https://example.org/feed.xml", target="115",
                      include="", exclude="", backfill=False, retry="")
        calls = []

        def fake_call(action, body):
            calls.append(action)
            if action == "preview":
                return dict(items=[dict(share_url=body["items"][0]["link"],
                                        supported_targets=["115"])])
            return dict(provider="115", submitted_count=1)

        with patch.object(p, "request", side_effect=rss), \
                patch.object(p, "api_config", return_value=fake_call), \
                patch.object(p, "media_get", return_value=lambda path: {}), \
                patch.object(p.follow, "organize_settings", return_value=({}, 2)):
            p.execute(params, self.ctx, state)  # 首轮记基线
            result = p.execute(params, self.ctx, state)
        self.assertEqual(result["accepted"], 1)
        self.assertEqual(len(state["chase_log"]), 2)
        self.assertEqual(state["chase_log"][1]["result"], "none")
        record = state["chase_log"][0]
        self.assertEqual(record["result"], "transferred")
        self.assertEqual(record["episodes"], [2])
        self.assertEqual(record["source"], "115网盘")
        show = next(iter(state["series"].values()))
        self.assertIn("2", show["sent_at"])

    def test_execute_error_writes_attention(self):
        state = dict(sources={}, checks={}, history=[], series={})
        params = dict(self.params, feeds="https://example.org/feed.xml", target="115",
                      include="", exclude="", backfill=False, retry="")
        with patch.object(p, "request", side_effect=RuntimeError("订阅超时")), \
                patch.object(p, "api_config", return_value=lambda a, b: {}), \
                patch.object(p, "media_get", return_value=lambda path: {}), \
                patch.object(p.follow, "organize_settings", return_value=({}, 2)):
            with self.assertRaises(RuntimeError):
                p.execute(params, self.ctx, state)
        self.assertEqual(state["chase_log"][0]["result"], "attention")

    def test_run_cycle_early_gap_and_cooldown(self):
        now = time.time()
        url = "https://mikanani.me/RSS/Bangumi?bangumiId=1"
        fid = p.uid(url)
        show = dict(name="星海", season=1, latest=5, total=12, tmdb="1", weekday="星期一",
                    inventory=[1, 2, 4, 5], stock_ok=True, inventory_time=now, synced=now,
                    stock_missing=[3])
        show["stock_key"] = p.follow.identity(show)
        state = dict(sources={fid: dict(url=url, enabled=True, mid="1", sid="a",
                                        custom_rss=True, polled=now)},
                     checks={fid: dict(completed=now)}, history=[], series={"a": show},
                     autoRound=dict(start=now, remaining=[], dispatch=[]),
                     last_work="inventory", stock_checked=now, automationVersion=21)
        p.save_state(state, self.ctx)
        params = dict(self.params, inventory=True, fill_gaps=True, token="x", interval="6")
        ctx = dict(self.ctx, params=params, _heartbeat=True)
        seen = []

        def fake_full_run(run_params, context):
            seen.append(run_params["_batch_feed"])
            context["_processed"].append(run_params["_batch_feed"])
            return dict(accepted=0)

        with patch.object(p, "full_run", side_effect=fake_full_run):
            p.run_cycle(params, ctx)
            self.assertEqual(seen, [fid])  # 未到期但中间缺集，提前纳入
            saved = p.load_state(ctx)
            self.assertEqual(saved["chase_cooldown"]["a"]["gaps"], [3])
            p.run_cycle(params, ctx)
            self.assertEqual(seen, [fid])  # 30 分钟冷却内不重复触发

    def test_state_compat_and_trim(self):
        state = dict(sources={}, checks={}, history=[dict(time="x", text="y", sent=[], errors=[])] * 50,
                     chase_log=[chase.make_record(NOW + i, "a", "甲", "none") for i in range(320)],
                     chase_cooldown={"old": dict(gaps=[1], at=time.time() - 8 * 86400)})
        p.save_state(state, self.ctx)
        loaded = p.load_state(self.ctx)
        self.assertEqual(len(loaded["history"]), 40)
        self.assertLessEqual(len(loaded["chase_log"]), 300)
        self.assertEqual(loaded["chase_cooldown"], {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
