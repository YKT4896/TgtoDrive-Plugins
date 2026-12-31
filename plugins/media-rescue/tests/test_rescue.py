import inspect
import re
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import plugin
from rescue_api import TTD, Drive, Stop, directories
from rescue_names import (PRESETS, bundle, confidence, infer, match, output,
                          parse, render, specs)


def file(fid, name, parent="33", folder=False):
    return {
        "id": fid,
        "name": name,
        "parent": parent,
        "folder": folder,
        "stamp": 0,
        "size": "77",
    }


class Disk:
    def __init__(self):
        self.paths = {"11": ["0", "11"], "22": ["0", "22"], "33": ["0", "11", "33"]}
        self.data = [
            file("33", "庆余年第二季", "11", True),
            file("41", "01.mkv"),
            file("42", "01.zh-CN.srt"),
            file("43", "02.mkv"),
        ]
        self.writes = []
        self.fail = False

    def folder(self, cid):
        return self.paths[cid], [x.copy() for x in self.data if x["parent"] == cid]

    def invoke(self, method, ids, target=None):
        self.writes.append(method)
        if method == "fs_rename":
            for x in self.data:
                x["name"] = dict(ids).get(x["id"], x["name"])
        elif method == "fs_move":
            if self.fail:
                raise Stop("timeout")
            for x in self.data:
                if x["id"] in ids:
                    x["parent"] = target
        else:
            raise AssertionError(method)


class Rescue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="tests")
        self.addCleanup(temp.cleanup)
        self.params = {"token": "TEST_TOKEN"}
        self.ctx = {"data_dir": temp.name, "page_id": "rescue", "params": self.params}
        self.drive = Disk()
        self.ai = False
        self.id = 9
        self.calls = []
        self.env = {
            "115 影视整理": {
                "未识别目录": "11",
                "启用未识别目录": 1,
                "扫描来源目录": "22",
                "归档目录": "99",
            }
        }
        self.start(patch.object(plugin, "Drive", return_value=self.drive))
        self.start(patch.object(TTD, "call", side_effect=self.request))
        self.start(patch("time.sleep"))
        self.action("save", in_place=False)

    def start(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def request(self, path, query=None, body=None):
        self.calls.append(path)
        if path == "env":
            return self.env
        if path == "ai-media-parser/config":
            return {"config": {"enabled": self.ai}}
        if path == "toolbox/tmdb/config":
            return {"request_interval_ms": 3000}
        if path == "tmdb-regex-rules/search-tmdb":
            return {
                "results": [
                    {"title": "庆余年", "year": 2019, "id": 9, "media_type": "tv"}
                ]
            }
        if path == "organize-history/recognize-test":
            return {
                "result": {
                    "tmdb_id": self.id,
                    "media_type": "TV",
                    "season": 2,
                    "episode": int(re.search(r"E(\d+)", body["name"])[1]),
                }
            }
        if path == "organize-history":
            return [
                {
                    "file_id": "41",
                    "status": "success",
                    "timestamp": int(time.time()),
                    "tmdb_id": 9,
                },
                {"file_id": "43", "status": "success", "timestamp": 1},
            ]
        if path == "organize-history/run":
            return {"started": True}
        raise AssertionError(path)

    def action(self, action, **kw):
        return plugin.handle_page_action(action, kw, self.ctx)

    def execute(self, mode="preview"):
        self.action("queue", mode=mode)
        return plugin.run(self.params, self.ctx)

    def test_sample_only(self):
        r = self.action("sample", name="庆余年第二季/01.mkv")
        self.assertEqual(r["new"], "庆余年 (2019) S02E01.mkv")
        self.assertEqual(
            self.calls, ["toolbox/tmdb/config", "tmdb-regex-rules/search-tmdb"]
        )
        self.assertFalse(self.action("state")["preview"])
        with self.assertRaises(Stop):
            self.action("sample", name="bad.txt")

    def test_manual_inspection(self):
        self.action("save", in_place=True)
        self.drive.data[1]["stamp"] = int(time.time())
        self.assertEqual(self.execute("check")["预览"], 2)
        due = self.action("state")["due"]
        self.assertEqual(self.execute("check")["预览"], 2)
        self.assertEqual(self.action("state")["due"], due)
        self.assertEqual(self.calls.count("tmdb-regex-rules/search-tmdb"), 1)
        self.assertFalse(self.drive.writes)
        self.assertEqual(self.execute("apply")["已原地改名"], 1)
        self.assertEqual(self.drive.data[1]["name"], "01.mkv")

    def test_in_place_no_destination(self):
        self.params["trigger"] = True
        del self.env["115 影视整理"]["扫描来源目录"]
        del self.drive.paths["22"]
        self.action("save", in_place=True)
        self.execute("check")
        self.assertEqual(self.execute("apply")["已原地改名"], 2)
        self.assertEqual(self.drive.writes, ["fs_rename", "fs_rename"])
        self.assertEqual(self.drive.data[2]["name"], "庆余年 (2019) S02E01.zh-CN.srt")
        self.assertEqual(
            [x["parent"] for x in self.drive.data], ["11", "33", "33", "33"]
        )
        self.assertNotIn("organize-history/run", self.calls)
        self.assertEqual(self.execute("apply")["跳过"], 2)

    def test_change_to_move(self):
        self.action("save", in_place=True)
        self.execute("check")
        self.execute("apply")
        self.action("save", in_place=False)
        with self.assertRaises(Stop):
            self.execute("apply")
        self.assertEqual(self.execute("check")["预览"], 2)
        self.assertEqual(self.execute("apply")["已回送"], 2)
        self.assertEqual(self.drive.writes.count("fs_rename"), 2)

    def test_in_place_recovery(self):
        self.action("save", in_place=True)
        self.execute("check")
        invoke = self.drive.invoke

        def lost(*args):
            invoke(*args)
            raise Stop("断开")

        with (
            patch.object(self.drive, "invoke", side_effect=lost),
            self.assertRaises(Stop),
        ):
            self.execute("apply")
        with self.assertRaises(Stop):
            self.action("save", in_place=False)
        self.assertEqual(self.execute("apply")["已原地改名"], 2)
        self.assertEqual(self.drive.writes, ["fs_rename", "fs_rename"])

    def test_old_queue_is_inert(self):
        db = plugin.Store(self.ctx)
        db.put("cfg", {"auto": True, "source": "11", "target": "22"})
        db.put("queued", "apply")
        db.put("preview", ["old"])
        db.close()
        self.assertIn("状态", plugin.run(self.params, self.ctx))
        state = self.action("state")
        self.assertTrue(state["config"]["in_place"])
        self.assertFalse(state["config"]["auto"])
        self.assertFalse(state["queued"])
        self.assertFalse(state["ready"])
        self.assertEqual(self.calls, [])

    def test_first_run_local(self):
        db = plugin.Store(self.ctx)
        db.put("cfg", {})
        db.close()
        self.assertTrue(self.action("state")["config"]["in_place"])
        self.execute("check")
        self.assertEqual(len(self.action("state")["last"]["examples"]), 2)
        self.id = 999
        self.execute("apply")
        self.assertFalse(self.action("state")["ready"])
        self.id = 9
        self.execute("check")
        self.execute("apply")
        self.assertEqual(self.drive.writes, ["fs_rename", "fs_rename"])
        self.assertTrue(self.action("state")["ready"])
        self.assertFalse(self.action("state")["config"]["auto"])
        self.action("save", auto=True)
        self.action("save", in_place=False)
        self.assertFalse(self.action("state")["ready"])
        self.assertFalse(self.action("state")["config"]["auto"])

    def test_directory_names(self):
        with patch.object(
            TTD, "call", return_value={"path": "/影视/未识别", "cid": "11"}
        ) as get:
            self.assertEqual(self.action("resolve", id="11")["name"], "/影视/未识别")
            get.assert_called_once_with(
                "directory-selector/resolve", {"provider": "115", "folder_id": "11"}
            )
            with self.assertRaises(Stop):
                self.action("resolve", id="22")

    def test_manual_snapshot(self):
        self.execute("check")
        self.drive.data.append(file("51", "03.mkv"))
        self.drive.data.append(file("52", "01.en.srt"))
        result = self.execute("apply")
        self.assertEqual(result["已回送"], 1)
        self.assertEqual(
            [r["name"] for r in self.drive.folder("33")[1]],
            ["01.mkv", "01.zh-CN.srt", "03.mkv", "01.en.srt"],
        )

    def test_queued_apply_and_expiry(self):
        # Page confirmation is the authorization: heartbeat may execute it,
        # but an expired queue is dropped without writing.
        self.execute("check")
        self.action("queue", mode="apply")
        with patch("time.time", return_value=time.time() + 7201):
            plugin.run(self.params, self.ctx)
        self.assertFalse(self.drive.writes)
        self.assertFalse(self.action("state")["queued"])
        self.action("queue", mode="apply")
        plugin.run(self.params, self.ctx)
        self.assertTrue(self.drive.writes)

    def test_missing_env_forbids_move(self):
        self.env = {}
        self.action("save", source="11", target="22", in_place=False)
        self.assertEqual(self.execute("check")["预览"], 2)
        with self.assertRaises(Stop):
            self.execute("apply")
        self.assertFalse(self.drive.writes)

    def test_season_conflict(self):
        self.drive.data[1]["name"] = "S01E03.mkv"
        self.assertEqual(self.execute("check")["待确认"], 1)
        self.assertEqual(self.execute("apply")["已回送"], 1)
        self.assertTrue(parse("庆余年2.第03集.mkv", [])["ambiguous"])
        self.assertEqual(self.drive.data[1]["parent"], "33")

    def test_size_changed_after_rename(self):
        self.execute("check")
        invoke = self.drive.invoke

        def changing(*args):
            invoke(*args)
            self.drive.data[1]["size"] = "99"

        with (
            patch.object(self.drive, "invoke", side_effect=changing),
            self.assertRaises(Stop),
        ):
            self.execute("apply")
        self.assertTrue(self.action("state")["pending"])
        self.assertEqual(self.drive.writes, ["fs_rename"])

    def test_fast_archive(self):
        self.drive.data = self.drive.data[:3]
        self.execute("check")
        invoke = self.drive.invoke

        def fast(method, *args):
            invoke(method, *args)
            if method == "fs_move":
                for x in self.drive.data:
                    if x["parent"] == "22":
                        x["parent"] = "99"

        with patch.object(self.drive, "invoke", side_effect=fast):
            self.execute("apply")
        d = self.action("state")
        self.assertFalse(d["pending"])
        self.assertTrue(d["ready"])
        self.assertEqual(d["records"][0]["status"], "已入库")
        self.assertEqual(self.drive.writes.count("fs_move"), 1)

    def test_delayed_archive(self):
        self.drive.data = self.drive.data[:3]
        self.execute("check")
        invoke = self.drive.invoke

        def lost(method, *args):
            invoke(method, *args)
            if method == "fs_move":
                self.drive.data = []
                raise Stop("timeout")

        with (
            patch.object(self.drive, "invoke", side_effect=lost),
            self.assertRaises(Stop),
        ):
            self.execute("apply")
        # Move outcome was unconfirmed, so auto stays locked until verified.
        self.assertFalse(self.action("state")["ready"])
        self.assertEqual(self.action("history")["count"], 1)
        self.assertTrue(self.action("state")["ready"])
        self.assertFalse(self.action("state")["pending"])
        self.assertEqual(self.drive.writes.count("fs_move"), 1)

    def test_archive_refresh(self):
        self.execute("check")
        self.execute("apply")
        self.assertTrue(self.action("state")["ready"])
        self.assertEqual(self.action("state")["awaiting"], 2)
        self.action("history")
        self.action("history")
        self.assertEqual(self.calls.count("organize-history"), 1)
        self.assertEqual(self.action("state")["awaiting"], 1)
        self.assertTrue(self.action("state")["ready"])

    def test_original_stem_late_subtitle(self):
        self.action("save", in_place=True)
        self.execute("check")
        self.execute("apply")
        self.drive.data.append(file("80", "01.en.srt"))
        self.action("save", in_place=False)
        self.execute("check")
        self.execute("apply")
        self.assertEqual(self.drive.data[-1]["parent"], "22")
        self.assertEqual(self.drive.data[-1]["name"], "庆余年 (2019) S02E01.en.srt")

    def test_large_directory(self):
        self.drive.data = [self.drive.data[0]] + [
            file(str(i + 1000), f"{i + 1:03d}.mkv") for i in range(102)
        ]
        self.assertEqual(self.execute("check")["预览"], 100)
        self.execute("check")
        ids = {r["id"] for r in self.action("state")["records"]}
        self.assertEqual(self.action("state")["total"], 102)
        self.assertEqual(self.calls.count("tmdb-regex-rules/search-tmdb"), 1)
        self.assertTrue(ids)

    def test_movie_and_subtitles(self):
        self.drive.data = [
            file("101", "电影名.2023.2160p.HDR.mkv", "11"),
            file("102", "电影名.2023.2160p.HDR.zh.srt", "11"),
        ]

        def movie(path, query=None, body=None):
            if path.endswith("search-tmdb"):
                return {
                    "results": [
                        {
                            "title": "电影名",
                            "year": 2023,
                            "id": "1019",
                            "media_type": "movie",
                        }
                    ]
                }
            if path.endswith("recognize-test"):
                return {
                    "result": {
                        "tmdb_id": "1019",
                        "media_type": "MOVIE",
                        "recognized": True,
                    }
                }
            return self.request(path, query, body)

        with patch.object(TTD, "call", side_effect=movie):
            self.execute("check")
            self.assertEqual(self.execute("apply")["已回送"], 1)
            self.assertEqual(
                self.drive.folder("22")[1][1]["name"], "电影名 (2023) 2160p.HDR.zh.srt"
            )

    def test_history_wrong_episode(self):
        self.execute("check")
        self.execute("apply")
        with patch.object(
            TTD,
            "call",
            return_value=[
                {
                    "file_id": "41",
                    "status": "success",
                    "timestamp": int(time.time()),
                    "episode": 9,
                }
            ],
        ):
            self.assertEqual(self.action("history")["count"], 0)
        self.assertTrue(self.action("state")["ready"])

    def test_manifest(self):
        m = json.loads(Path("plugin.json").read_text(encoding="utf8"))
        self.assertEqual(m["version"], "0.1.0")
        self.assertEqual(m["heartbeat"]["cron"], "17 * * * *")
        self.assertEqual(str(inspect.signature(plugin.run)), "(params, context)")
        self.assertFalse(inspect.iscoroutinefunction(plugin.run))
        for f in ("page_html", "page_js", "page_css"):
            self.assertTrue(Path(m["sidebar"][0][f]).is_file())
        self.assertLess(len(json.dumps(self.action("state"))), 1000000)

    def test_cancel_and_default(self):
        self.action("queue", mode="preview")
        self.action("queue", mode="cancel")
        self.assertIn("状态", plugin.run({}, self.ctx))
        self.assertFalse(self.calls)
        with self.assertRaises(Stop):
            self.action("queue", mode="apply")
        with self.assertRaises(Stop):
            self.action("save", source="0")

    def test_queued_check_survives_cooldown(self):
        self.action("queue", mode="check")
        db = plugin.Store(self.ctx)
        db.put("cool", time.time() + 600)
        db.close()
        with self.assertRaises(Stop):
            plugin.run(self.params, self.ctx)
        self.assertEqual(self.action("state")["queued"], "check")
        db = plugin.Store(self.ctx)
        db.put("cool", 0)
        db.close()
        plugin.run(self.params, self.ctx)
        self.assertIsNone(self.action("state")["queued"])

    def test_preview_apply(self):
        self.assertEqual(self.execute()["预览"], 2)
        self.assertEqual(self.execute()["预览"], 2)
        self.assertEqual(self.drive.writes, [])
        self.assertEqual(self.execute("apply")["已回送"], 2)
        self.assertEqual(self.calls.count("tmdb-regex-rules/search-tmdb"), 1)
        self.assertNotIn("organize-history/run", self.calls)
        self.assertNotIn("ai-media-parser/recognize", self.calls)
        self.assertEqual(self.drive.data[2]["name"], "庆余年 (2019) S02E01.zh-CN.srt")
        self.assertEqual(len(self.drive.folder("22")[1]), 3)
        self.assertNotIn("TEST_TOKEN", json.dumps(self.action("state")))
        for p in Path(self.ctx["data_dir"]).glob("*"):
            self.assertNotIn(b"TEST_TOKEN", p.read_bytes())

    def test_schedule(self):
        self.params.update(trigger=True, subs=False)
        self.execute()
        with self.assertRaises(Stop):
            self.action("save", auto=True)
        self.execute("apply")
        self.assertTrue(self.action("state")["ready"])
        self.drive.data.extend([file("90", "03.mkv"), file("91", "04.mkv")])
        self.action("save", auto=True)
        n = len(self.calls)
        self.assertIn("状态", plugin.run(self.params, self.ctx))
        self.assertEqual(len(self.calls), n)
        with patch("time.time", return_value=time.time() + 21600):
            self.assertEqual(plugin.run(self.params, self.ctx)["已回送"], 2)
        self.assertEqual(self.calls.count("organize-history/run"), 2)
        self.assertEqual(self.drive.data[2]["parent"], "33")

    def test_empty(self):
        self.drive.data = []
        self.assertEqual(self.execute()["扫描"], 0)
        self.assertEqual(self.calls, ["env"])

    def test_native_mismatch(self):
        self.execute()
        self.id = 10
        self.assertEqual(self.execute("apply")["待确认"], 2)
        self.assertFalse(self.drive.writes)
        self.assertEqual(self.execute("apply")["跳过"], 2)

    def test_block_ai(self):
        self.execute()
        for ai in (True, "1", None):
            self.ai = ai
            with self.assertRaises(Stop):
                self.execute("apply")
        self.assertNotIn("organize-history/recognize-test", self.calls)
        self.assertFalse(self.drive.writes)

    def test_directory_guard(self):
        self.execute()
        self.drive.paths["22"] = ["0", "11", "22"]
        with self.assertRaises(Stop):
            self.execute("apply")
        self.drive.paths["22"] = ["0", "22"]
        self.env["115 影视整理"]["扫描来源目录"] = "44"
        with self.assertRaises(Stop):
            self.execute("apply")
        self.assertFalse(self.drive.writes)

    def test_conflict(self):
        self.drive.data.append(file("55", "庆余年 (2019) S02E01.mkv", "22"))
        self.assertEqual(self.execute()["待确认"], 1)
        self.assertEqual(self.execute("apply")["已回送"], 1)
        self.assertEqual(self.drive.data[1]["name"], "01.mkv")

    def test_interruption(self):
        self.execute()
        self.drive.fail = True
        with self.assertRaises(Stop):
            self.execute("apply")
        self.assertTrue(self.action("state")["pending"])
        with self.assertRaises(Stop):
            self.execute()
        self.drive.fail = False
        self.assertEqual(self.execute("apply")["已回送"], 2)
        self.assertEqual(self.drive.writes.count("fs_rename"), 2)
        self.assertFalse(self.action("state")["pending"])

    def test_abandon(self):
        self.execute()
        self.drive.fail = True
        with self.assertRaises(Stop):
            self.execute("apply")
        self.action("abandon")
        self.assertFalse(self.action("state")["preview"])
        self.assertEqual(self.execute()["跳过"], 1)

    def test_history(self):
        self.execute()
        self.execute("apply")
        self.execute("apply")
        states = {x["id"]: x["status"] for x in self.action("state")["records"]}
        self.assertEqual(states, {"41": "已入库", "43": "已回送"})

    def test_return(self):
        self.execute()
        self.execute("apply")
        self.drive.data[1]["parent"] = "33"
        self.assertEqual(self.execute("apply")["跳过"], 1)
        self.assertEqual(self.drive.writes.count("fs_move"), 2)

    def test_reassign_returned(self):
        self.execute()
        self.execute("apply")
        self.drive.data[1]["parent"] = "33"
        self.execute("apply")
        self.action("search", title="庆余年", kind="tv", id="41")
        with self.assertRaises(Stop):
            self.action("choose", index=0, id="41", tmdb="9", season=2, episode=1)
        self.action("choose", index=0, id="41", tmdb="9", season=2, episode=3)
        self.execute("check")
        self.assertEqual(self.execute("apply")["已回送"], 1)

    def test_batch(self):
        self.drive.data[0]["name"] = "别名第二季"
        self.assertEqual(self.execute()["待确认"], 2)
        self.action("search", title="庆余年", kind="tv", id="41")
        with self.assertRaises(Stop):
            self.action("choose", index=0, id="41", tmdb="8", season=2, episode=1)
        self.action(
            "choose",
            index=0,
            id="41",
            tmdb="9",
            season=2,
            episode=1,
            batch=True,
            remember=True,
        )
        self.assertEqual(self.execute("apply")["已回送"], 2)
        self.drive.data.append(file("50", "03.mkv"))
        self.assertEqual(self.execute()["预览"], 1)

    def test_limits(self):
        db = plugin.Store(self.ctx)
        self.addCleanup(db.close)
        api = TTD(self.params, db)
        api.limits()
        self.assertEqual(api.gap, 3)
        api.count = 100
        with self.assertRaises(Stop):
            api.search("A", "movie")

    def test_template_library_and_sample_preview(self):
        self.action("save", in_place=True, template="library")
        r = self.action("sample", name="庆余年第二季/01.1080P.AVC.mkv")
        self.assertEqual(r["new"], "庆余年.2019.S02E01.第1集.1080p.H.264.mkv")
        self.assertEqual(r["confidence"], "high")
        # Unsaved custom template previews without persisting.
        r = self.action("sample", name="庆余年第二季/01.mkv", template="custom",
                        template_tv="{title} S{season:02d}E{episode:02d}{ext}")
        self.assertEqual(r["new"], "庆余年 S02E01.mkv")
        self.assertEqual(self.action("state")["config"]["template"], "library")
        self.execute("check")
        self.execute("apply")
        self.assertEqual(self.drive.data[1]["name"],
                         "庆余年.2019.S02E01.第1集.mkv")

    def test_undo_in_place(self):
        self.action("save", in_place=True)
        self.execute("check")
        self.execute("apply")
        rec = [r for r in self.action("state")["records"] if r["id"] == "41"][0]
        self.assertTrue(rec["undoable"])
        self.action("undo", id="41")
        self.assertEqual(plugin.run(self.params, self.ctx), {"撤销": 1})
        names = {x["id"]: x["name"] for x in self.drive.data}
        self.assertEqual(names["41"], "01.mkv")
        self.assertEqual(names["42"], "01.zh-CN.srt")

    def test_undo_move_back(self):
        self.execute("check")
        self.execute("apply")
        self.action("undo", id="43")
        plugin.run(self.params, self.ctx)
        f = [x for x in self.drive.data if x["id"] == "43"][0]
        self.assertEqual((f["parent"], f["name"]), ("33", "02.mkv"))

    def test_batch_waiting_and_stats(self):
        self.drive.data[0]["name"] = "别名第二季"
        self.execute("check")
        state = self.action("state", waiting=True)
        self.assertEqual(state["stats"]["waiting"], 2)
        ids = [r["id"] for r in state["records"]]
        self.assertEqual(self.action("batch_ignore", ids=ids)["count"], 2)
        self.assertEqual(self.action("state")["stats"]["waiting"], 0)
        self.assertEqual(self.action("batch_reset", ids=ids)["count"], 2)

    def test_state_plan_for_confirm(self):
        self.execute("check")
        state = self.action("state")
        self.assertEqual(len(state["plan"]), 2)
        self.assertEqual(state["plan"][0]["confidence"], "high")
        self.assertIn("library", state["presets"])


class Guards(unittest.TestCase):
    def test_ids(self):
        self.assertEqual(
            directories(
                {"115": {"启用未识别目录": True, "未识别目录": "9250000000000000011"}}
            )["source"],
            "9250000000000000011",
        )
        self.assertEqual(
            directories({"115音乐": {"启用未识别目录": True, "未识别目录": 11}})[
                "source"
            ],
            "",
        )

    def test_throttle(self):
        with tempfile.TemporaryDirectory(dir="tests") as folder:
            db = plugin.Store({"data_dir": folder})
            try:
                a = TTD({"token": "TEST"}, db)
                exc = HTTPError("", 429, "", {"Retry-After": "300"}, None)
                with patch.object(a.http, "open", side_effect=exc) as send:
                    for _ in range(2):
                        with self.assertRaises(Stop):
                            a.search("test", "movie")
                    self.assertEqual(send.call_count, 1)
                self.assertGreater(db.get("cool"), time.time() + 295)
            finally:
                db.close()

    def test_folder(self):
        d = object.__new__(Drive)
        with (
            patch.object(d, "invoke", return_value={"path": [{"cid": "0"}]}),
            self.assertRaises(Stop),
        ):
            d.folder("11")
        with patch.object(
            d,
            "invoke",
            side_effect=[
                {
                    "path": [{"cid": "11"}],
                    "data": [{"fid": "51", "cid": "11", "n": "A"}],
                    "count": 2,
                },
                {
                    "path": [{"cid": "11"}],
                    "data": [{"cid": "52", "pid": "11", "n": "B"}],
                    "count": 2,
                },
            ],
        ):
            self.assertEqual(len(d.folder("11")[1]), 2)

    def test_names(self):
        self.assertEqual(
            parse("【某某资源】流.浪.地.球.Ⅱ.超高清.2160P.mkv", [])["title"],
            "流浪地球2",
        )
        self.assertEqual(parse("庆余年 第二季 第十二集.mp4", [])["episode"], 12)
        self.assertTrue(parse("Show.S02E03-E04.mkv", [])["ambiguous"])
        entries = [
            file("1", "Show.S02E01.mkv"),
            file("2", "Show.S02E02.mkv"),
            file("3", "03.mp4"),
        ]
        self.assertEqual(list(infer(entries, []))[-1][1]["season"], 2)
        self.assertEqual(
            len(
                bundle(
                    entries[-1],
                    "A.mp4",
                    entries + [file("4", "03.mkv"), file("5", "03.srt")],
                    True,
                )
            ),
            1,
        )

    def test_real_names(self):
        h = parse(
            "[GM-Team][国漫][仙逆][Renegade Immortal][2023][114][AVC][GB][1080P].mp4",
            [],
        )
        self.assertEqual(
            (h["title"], h["year"], h["season"], h["episode"], h["kind"]),
            ("仙逆", "2023", 1, 114, "tv"),
        )
        self.assertNotIn("]", h["suffix"])
        h = parse(
            "[Shridhuu][4K] Swallowed Star - 吞噬星空 Tunshi Xingkong - 243.mkv", []
        )
        self.assertEqual(
            (h["title"], h["episode"], h["kind"], h["suffix"]),
            ("吞噬星空", 243, "tv", "4K"),
        )
        h = parse("X战警 (2000) - 2160p.H.265.mkv", [])
        self.assertEqual((h["title"], h["year"], h["kind"]), ("X战警", "2000", "movie"))
        # Already-normalized names repeat the episode and must stay usable.
        h = parse("吞噬星空.2020.S01E250.第250集.2160p.H.265.mkv", [])
        self.assertEqual((h["episode"], h["ambiguous"]), (250, False))
        # A trailing "e" in a word is not an episode marker.
        h = parse("Movie.Name.2024.1080p.BluRay.x264-GROUP.mkv", [])
        self.assertEqual((h["title"], h["year"], h["kind"]), ("Movie Name", "2024", "movie"))
        h = parse("[ANi] 葬送的芙莉莲 - 28 [1080P][Baha][WEB-DL][AAC AVC][CHT].mp4", [])
        self.assertEqual((h["title"], h["episode"]), ("葬送的芙莉莲", 28))
        h = parse("[1080p] 某电影 (2024).mkv", [])
        self.assertEqual((h["title"], h["year"], h["suffix"]), ("某电影", "2024", "1080p"))
        # Generic transfer folders are not titles.
        self.assertEqual(parse("243.mkv", ["115闪推"])["title"], "")
        item = {"title": "仙逆", "year": "2023", "kind": "tv", "id": "1"}
        h = parse(
            "[GM-Team][国漫][仙逆][Renegade Immortal][2023][114][AVC][GB][1080P].mp4",
            [],
        )
        self.assertTrue(output("x.mp4", h, item).startswith("仙逆 (2023) S01E114"))

    def test_match_season_year(self):
        class API:
            def search(self, title, kind):
                return [
                    {
                        "id": "9",
                        "title": "庆余年",
                        "year": "2019",
                        "kind": "tv",
                        "original": "",
                    }
                ]

        class DB:
            def get(self, key):
                return None

        # Season named with its own year still matches the lone TMDB hit.
        h = parse("庆余年.2024.S02E01.2160p.mkv", [])
        self.assertEqual(match(API(), DB(), h)["id"], "9")
        # A movie with a mismatched year stays unconfirmed.
        h = parse("庆余年.2024.mkv", [])
        self.assertIsNone(match(API(), DB(), h))



class Templates(unittest.TestCase):
    def test_presets_and_cleanup(self):
        h = parse("[GM-Team][国漫][仙逆][2023][173][AVC][GB][1080P].mp4", [])
        item = {"title": "仙逆", "year": "2023", "kind": "tv",
                "id": "223911", "original": ""}
        self.assertEqual(render(PRESETS["library"]["tv"], "x.mp4", h, item),
                         "仙逆.2023.S01E173.第173集.1080p.H.264.mp4")
        self.assertEqual(render(PRESETS["emby"]["tv"], "x.mp4", h, item),
                         "仙逆 (2023) - S01E173 1080p.mp4")
        self.assertEqual(specs(parse("a.4K.HEVC.mkv", [])),
                         {"resolution": "2160p", "codec": "H.265",
                          "source": "", "audio": ""})
        movie = {"title": "某电影", "year": "2024", "kind": "movie",
                 "id": "1", "original": ""}
        self.assertEqual(
            render(PRESETS["library"]["movie"], "x.mkv",
                   parse("某电影.2024.mkv", []), movie), "某电影 (2024).mkv")
        self.assertEqual(confidence(h, item), "high")
        self.assertEqual(confidence(dict(h, year="2024"), item), "medium")
        self.assertEqual(confidence(dict(h, ambiguous=True), item), "low")
