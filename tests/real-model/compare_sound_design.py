"""Opt-in A/B run. Use test_configured_provider's settings and acceptance flags."""
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_configured_provider as live

SCENES = {
    "paper": ("3秒，手里的一张薄纸缓缓揉紧，末尾松开，近距离，安静背景。", 3),
    "distance": ("4秒，隔着厚墙隐约听到远处平稳的低沉轰鸣，不要节拍或明显起伏。", 4),
    "signal": ("1秒，两次短促柔和的提示，第二次更轻更亮，留出清楚的间隔，干净收尾。", 1),
    "washer": ("制作8秒的洗衣机洗涤运行声，包括机械运行声、滚筒翻动、水声、衣物摩擦声。", 8),
    "impact": ("制作2秒的空心金属杯掉在石台上的声音，有短促撞击和逐渐消退的余响。", 2),
    "fan": ("制作4秒恒速风扇的平稳背景声，避免明显起伏。", 4),
}


def run(variant, names):
    if not live.ENABLED or not live.SETTINGS or variant not in ("off", "on"):
        raise SystemExit("Set real-model acceptance, settings copy and off/on variant")
    cls = live.ConfiguredRealModelAcceptanceTest
    original = live.LiveAgentService.start

    def start(service, **env):
        return original(service, ANAE_SOUND_DESIGN=variant, **env)

    with patch.object(live.LiveAgentService, "start", start):
        cls.setUpClass()
    try:
        case = cls()
        root = live.REPO / "work/m3-05s/real" / variant / cls.run_dir.name
        root.mkdir(parents=True, exist_ok=True)
        print(root, cls.profile["model"], flush=True)
        for name in names:
            prompt, duration = SCENES[name]
            session = case.client.post(live.PROJECTS, {"graphId": "design-test", "seed": 11}).json["value"]["sessionId"]
            url = f"{live.PROJECTS}/{session}"
            before = dict(cls.usage)
            events, _ = case._task(session, prompt, mode="create")
            record = {"prompt": prompt, "variant": variant, "model": cls.profile["model"],
                      "usage": {k: v-before[k] for k, v in cls.usage.items()},
                      "events": [e["type"] for e in events]}
            for e in events:
                if e["type"] == "plan.created":
                    record["plan"] = e["payload"]["plan"]
                if e["type"] == "draft.created":
                    draft = e["payload"]["draft"]
                    applied = case.client.post(f"{url}/agent/drafts/{draft['draftId']}/apply", {})
                    case.assertEqual(applied.status_code, 200)
                    record["graph"] = case.client.get(url+"/graph").json["value"]["graph"]
                    wav = case.client.post(url+"/preview", {"durationSeconds": duration, "sampleRate": 48000, "channels": 1})
                    case.assertEqual(wav.status_code, 200)
                    record["metrics"] = live.wav_metrics(wav.body)
                    (root / (name+".wav")).write_bytes(wav.body)
            (root / (name+".json")).write_text(json.dumps(record, ensure_ascii=False), "utf8")
            print(name, record["events"][-3:], record.get("metrics"), record["usage"], flush=True)
    finally:
        cls.tearDownClass()


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2:] or ["washer", "impact", "fan"])
