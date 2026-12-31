"""キャラLoRA学習の土台: データセット構築と学習計画。

設定画（自前生成）から学習画像を用意し、トリガートークン付き
キャプションでSDXL LoRAを学習する流れの準備部分。既存作品の
画像は学習に使わない。商用化・配布・公開前提なし（個人利用）。

Mac 32GBでの可否（2026-12-31実機確認）:
- torch 2.8 / diffusers 0.36 / accelerate 1.10 / MPS利用可、空き257GiB
- peft未導入（diffusersのLoRA学習に必要、小さいパッケージ）
- SDXL UNet fp16約5GB＋LoRA勾配・optimizer・活性化で、768px・
  batch1・gradient checkpointingなら概ね16〜24GBに収まる見込み
- ただしMPS学習は遅く、1500ステップで数時間級。速度より完成度
  前提なら夜間学習が現実的
"""
import hashlib
import re

# キャプションに残す不変要素だけを拾うための語彙。
_INVARIANT_WORDS = (
    "hair", "eyes", "1boy", "1girl", "solo", "upper body",
    "bust portrait", "monochrome", "grayscale",
)
# 学習で固定したくない可変要素（表情・場面・ポーズ）。
_VARIABLE_WORDS = (
    "smile", "smiling", "crying", "angry", "blush", "open mouth",
    "looking at viewer", "looking away", "sitting", "standing",
    "running", "classroom", "street", "night", "rain",
)


def trigger_token(character_name: str) -> str:
    """キャラ名から衝突しにくいトリガートークンを作る。"""
    slug = re.sub(r"[^a-z0-9]+", "", str(character_name or "").lower())
    digest = hashlib.sha1(str(character_name or "").encode()).hexdigest()[:6]
    return "chr{}{}".format(slug[:12] or "char", digest)


def lora_caption(character_name: str, fixed_block: str = "") -> str:
    """固定ブロックから不変要素だけ残したキャプションを作る。

    表情・場面などの可変要素をキャプションに残すと、LoRAが
    それまで固定してしまいコマごとの変化が付けられなくなる。
    """
    trigger = trigger_token(character_name)
    kept = []
    for segment in str(fixed_block or "").split(","):
        text = segment.strip().strip("()")
        text = re.sub(r":[\d.]+$", "", text).strip()
        low = text.lower()
        if not text or low == str(character_name or "").lower():
            continue
        if any(word in low for word in _VARIABLE_WORDS):
            continue
        if any(word in low for word in _INVARIANT_WORDS):
            kept.append(text)
    parts = [trigger] + kept
    if "monochrome" not in " ".join(parts).lower():
        parts.append("monochrome")
    return ", ".join(parts)


def build_dataset_manifest(character_name: str, image_paths,
                           fixed_block: str = "") -> dict:
    """学習画像リストからマニフェスト（画像＋キャプション）を作る。"""
    caption = lora_caption(character_name, fixed_block)
    items = [{"image": str(path), "caption": caption}
             for path in image_paths or []]
    return {
        "character": character_name,
        "trigger": trigger_token(character_name),
        "caption": caption,
        "items": items,
        "count": len(items),
        # 20枚未満は過学習・崩れの危険。設定画の候補生成で増やす。
        "ready": len(items) >= 20,
        "recommended_count": "20〜30",
    }


def training_plan(image_count: int, resolution: int = 768,
                  epochs: int = 10, rank: int = 16) -> dict:
    """Mac 32GB前提の学習計画とメモリ・時間の概算。"""
    steps = max(0, int(image_count)) * int(epochs)
    # 768px batch1 gradient checkpointing の概算（GB）。
    memory_gb = 14.0 + (resolution / 768.0) ** 2 * 6.0 + rank * 0.05
    return {
        "resolution": resolution,
        "batch_size": 1,
        "gradient_checkpointing": True,
        "rank": rank,
        "alpha": rank,
        "learning_rate": 1e-4,
        "epochs": epochs,
        "total_steps": steps,
        "estimated_memory_gb": round(memory_gb, 1),
        "fits_32gb": memory_gb <= 26.0,
        # MPSでSDXL LoRA 1ステップ概ね8〜15秒（未実測の概算）。
        "estimated_hours": [round(steps * 8 / 3600, 1),
                            round(steps * 15 / 3600, 1)],
        "requires": ["peft（未導入）", "設定画20〜30枚",
                     "Illustrious XLをdiffusers形式へ変換または単体読み込み対応"],
        "notes": "既存作品は学習しない。商用化・配布・公開前提なし。",
    }


# 学習画像のバリエーション（表情・角度・構図）。不変要素（髪・性別・
# 服装）は固定ブロック側で毎回同じにし、ここでは可変要素だけを変える。
# 可変要素をキャプションには入れないため、LoRAは不変要素だけを覚える。
VARIATIONS = (
    "neutral expression, facing viewer, upper body",
    "gentle smile, facing viewer, bust portrait",
    "serious expression, three-quarter view, upper body",
    "surprised expression, facing viewer, bust portrait",
    "soft smile, looking to the side, upper body",
    "determined expression, slight low angle, upper body",
    "calm expression, profile view, bust portrait",
    "happy smile, head tilt, upper body",
    "worried expression, three-quarter view, bust portrait",
    "neutral expression, looking down, upper body",
    "gentle smile, slight high angle, upper body",
    "embarrassed blush, facing viewer, bust portrait",
    "calm expression, facing viewer, waist up",
    "soft smile, three-quarter view, waist up",
    "serious expression, facing viewer, bust portrait",
    "surprised expression, looking to the side, upper body",
    "gentle smile, profile view, upper body",
    "neutral expression, slight low angle, bust portrait",
    "determined expression, facing viewer, waist up",
    "calm expression, head tilt, bust portrait",
    "happy smile, three-quarter view, upper body",
    "worried expression, facing viewer, upper body",
    "soft smile, looking down, bust portrait",
    "neutral expression, looking to the side, waist up",
)


def variation_prompt(fixed_block: str, variation: str) -> str:
    """学習画像1枚分の生成プロンプト（固定ブロック＋可変要素）。"""
    parts = [
        "solo, adult, exactly one character",
        str(fixed_block or "").strip(),
        str(variation or "").strip(),
        "plain white background, fully clothed, hairstyle clearly visible, "
        "monochrome manga ink style, clean finished line art, "
        "smooth gray tone shading, no text",
    ]
    return ", ".join(part for part in parts if part)


def parse_trigger_map(text: str) -> dict:
    """環境変数 MANGA_LORA_TRIGGERS（名前:トリガー,名前:トリガー）を読む。"""
    result = {}
    for pair in str(text or "").split(","):
        if ":" not in pair:
            continue
        name, trigger = pair.split(":", 1)
        name, trigger = name.strip(), trigger.strip()
        if name and trigger:
            result[name] = trigger
    return result


def inject_triggers(fixed_blocks, cast_names, trigger_map) -> list:
    """固定ブロック先頭へキャラごとのLoRAトリガーを差し込む。

    トリガーは学習時に不変要素（髪明度・性別・服装）と結び付けて
    あるため、2人コマでもどちらの髪がどちらのキャラかを生成側で
    固定する狙い。対応するトリガーが無いキャラはそのまま。
    """
    blocks = list(fixed_blocks or [])
    for index, name in enumerate(cast_names or []):
        trigger = (trigger_map or {}).get(str(name))
        if trigger and index < len(blocks) and trigger not in blocks[index]:
            blocks[index] = "{}, {}".format(trigger, blocks[index])
    return blocks
