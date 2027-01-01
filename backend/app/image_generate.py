import argparse
import json
import os
import re
from pathlib import Path
from typing import List, Optional, Union

import requests


NEGATIVE_PROMPT = (
    "worst quality, low quality, score_1, score_2, score_3, blurry, jpeg artifacts, "
    "halftone dots, screentone dots, moire, grid pattern, checkerboard, scanlines, "
    "screen pattern, dither pattern, noisy, grainy, dirty, smudged, "
    "color, colored, full color, colorful, saturated colors, rainbow, neon, colored hair, skin color, "
    "text, letters, numbers, watermark, signature, caption, speech bubble, speech balloons, dialogue balloon, "
    "gibberish text, fake text, pseudo text, alphabet, kanji, hiragana, katakana, "
    "logo, emblem, signboard text, book text, poster text, ui text, "
    "extra people, extra animals, duplicate characters, tiled faces, repeated faces, "
    "face pattern, crowd, many people, pattern background, "
    "bad hands, extra fingers, missing fingers, deformed hands, "
    "fused fingers, too many fingers, bad anatomy, deformed limbs, extra limbs, missing limbs, "
    "poorly drawn face, asymmetrical eyes, cross-eyed, cropped head, out of frame, "
    "child, teenager, school uniform, young-looking, "
    "comic page, manga page, comic strip, 4koma, panel borders, frame border, gutters, multiple panels, split screen, storyboard, "
    "diptych, triptych, mirrored face, split face, face divided in half, "
    "collage, tiled image, repeated subjects, duplicate, character sheet, model sheet, "
    "turnaround, character lineup, multiple poses, same character twice"
)
# 段階的に線を足す多段階生成: ラフ→下描き→線画→仕上げ。
# 同じseedで段階を進めることで構図を保ちながら線と陰影を足していく。
# 各段階は個別ファイルに保存され、確認・差し戻しができる。
STAGE_CONFIG = {
    "rough": {
        "steps": 14, "size_scale": 0.75, "suffix": "-rough",
        "style": "loose monochrome manga pencil rough, simple shapes, visible light construction lines, clear silhouette and readable gesture, minimal background detail",
    },
    "draft": {
        "steps": 20, "size_scale": 0.75, "suffix": "-draft", "strength": 0.75, "prev": "rough",
        "style": "monochrome manga underdrawing, defined contours, light pencil shading, clear facial features, simple background shapes",
    },
    "line": {
        "steps": 24, "size_scale": 1.0, "suffix": "-line", "strength": 0.75, "prev": "draft",
        "style": "monochrome manga line art, clean ink outlines, detailed hair strands, smooth gray tones, white background areas",
    },
    "final": {
        "steps": 40, "size_scale": 1.0, "suffix": "", "strength": 0.8, "prev": "line",
        "style": "monochrome anime illustration, Japanese manga ink style, crisp black line art, smooth gray tone shading, clean white areas",
    },
}
STAGES = tuple(STAGE_CONFIG)

# ユーザー決定（2026-12-31）: モノクロ漫画でよい。既定はモノクロ。
# カラーは表紙・見せ場用に MANGA_COLOR_MODE=color で残す。
COLOR_MODES = ("monochrome", "color")
MONOCHROME_PROMPT = "monochrome, grayscale, smooth gray tones, no color"
MONOCHROME_NEGATIVE = "color, colored, full color, colorful, colored hair, skin color, saturated colors"


def color_mode(environ=None) -> str:
    environ = os.environ if environ is None else environ
    mode = str(environ.get("MANGA_COLOR_MODE", "monochrome") or "monochrome").strip().lower()
    if mode not in COLOR_MODES:
        raise ValueError("MANGA_COLOR_MODEはmonochromeかcolorにしてください")
    return mode


def apply_monochrome_finish(image):
    """仕上げ: グレースケール化＋黒締め・白飛ばし＋軽いシャープネス。

    以前は posterize 6bit で階調を落としていたが、格子状アーティ
    ファクトとグレー潰れ・低コントラストが目立った（ユーザー指摘）。
    階調は落とさず、中央付近を軸にコントラストを上げて黒を締め
    白を飛ばし、メディアンフィルタで細かい格子・ノイズを均す。
    """
    from PIL import ImageFilter
    gray = image.convert("L").filter(ImageFilter.MedianFilter(3))
    lut = []
    for i in range(256):
        x = i / 255.0
        y = (x - 0.52) * 1.32 + 0.52
        lut.append(int(max(0.0, min(1.0, y)) * 255 + 0.5))
    gray = gray.point(lut)
    gray = gray.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2))
    return gray.convert("RGB")


def grid_artifact_penalty(image) -> float:
    """格子・モアレ状アーティファクトの強さ（候補採点の減点）。

    行・列平均輝度の隣接差が大きいほど周期的な格子が強い。
    実機の格子コマは合計約24、きれいな設定画は約6だった。
    10を超えた分を2倍して最大30点減点する。
    """
    gray = image.convert("L").resize((256, 256))
    pixels = list(gray.getdata())
    rows = [pixels[i * 256:(i + 1) * 256] for i in range(256)]
    row_means = [sum(r) / 256 for r in rows]
    col_means = [sum(rows[i][j] for i in range(256)) / 256 for j in range(256)]

    def alternation(means):
        return sum(abs(means[i] - means[i - 1]) for i in range(1, len(means))) / 255

    excess = alternation(row_means) + alternation(col_means) - 10.0
    return max(0.0, min(30.0, excess * 2.0))

ROUGH_NEGATIVE_PROMPT = (
    "text, letters, numbers, watermark, signature, caption, speech bubble, "
    "extra people, duplicate characters, extra fingers, deformed hands, "
    "comic page, manga page, comic strip, 4koma, panel borders, frame border, multiple panels, split screen, collage, tiled image"
)

CAMERA_COMPOSITIONS = {
    # 極端な構図指定は人物不在・巨大な目・群衆化を招くため、
    # 人物がはっきり写る中景寄りに弱める（実機目視で確認）。
    # CLIPは約77トークンで切れる（実機で130トークンの後半が切れた）。
    # 構図句は短くし、固定ブロックと描写へトークンを回す。
    "wide_shot": "medium shot, characters clearly visible large in foreground, "
        "upper bodies visible, heads inside frame",
    "medium_shot": "medium shot, upper body, heads inside frame",
    # 顔だけに寄ると目の巨大クローズアップになる（実機目視）。
    # 頭と肩まで入るバストアップに固定し、顔の占有率を抑える。
    "close_up_eyes": "bust portrait, head and shoulders, both eyes visible, full face in frame",
    "low_angle": "slight low angle, medium shot, upper body",
    "high_angle": "slight high angle, medium shot, upper body",
    "action_blur": "medium shot, gentle motion, characters in focus",
    "over_shoulder": "medium shot, both characters facing each other",
    "dutch_angle": "medium shot, slightly tilted camera angle",
    "detail": "medium close-up, hands and faces visible",
}

COMPOSITION_NEGATIVE_SPACE = {
    "wide_shot": "leave clear uncluttered negative space in the upper corner, simple background",
    "medium_shot": "leave a clean blank area opposite the character's gaze, simple background",
    "close_up_eyes": "keep the face unobstructed and leave a small clean margin beside the face",
    "low_angle": "reserve uncluttered negative space above and beside the subject",
    "high_angle": "reserve a simple uncluttered area in one corner away from the characters",
    "action_blur": "keep one side of the action frame visually quiet as negative space",
    "over_shoulder": "leave clean negative space in the open side of the composition",
    "dutch_angle": "reserve a simple uncluttered corner away from the tilted subject",
    "detail": "keep the detail unobstructed and leave a clean margin beside it",
}

# 構図ごとの追加ネガティブ。寄りのコマで起きやすい崩れを名指しで止める。
COMPOSITION_NEGATIVE = {
    "close_up_eyes": (
        "extreme close-up, macro shot, single eye, one eye only, giant eye, "
        "eyes filling the frame, face filling the whole frame, cropped forehead, cropped chin"
    ),
    "detail": "extreme close-up, macro shot, single eye, giant eye",
}


# 構図指定に関わらず止める崩れ。wide_shotでも目の巨大クローズアップが
# 再発したため（実機目視）、寄り以外のコマにも名指しで入れる。
GLOBAL_COMPOSITION_NEGATIVE = (
    "extreme close-up, macro shot, single eye, one eye only, giant eye, "
    "eyes filling the frame, face filling the whole frame, "
    "ghosting, double exposure, duplicated face, afterimage"
)

# 人物コマで背景だけになる崩れ（実機: wide_shotが無人の部屋になった）。
# 風景コマ（characters空）には付けない。
NO_PEOPLE_NEGATIVE = (
    "empty room, no people, scenery only, interior only, tiny distant figure"
)

# 頭が画面外に出て胴体だけになる崩れ（実機: wide_shotのコマ1）。
# 人物コマのみ。顔検出を部分的にすり抜けるため生成側でも止める。
HEAD_CROP_NEGATIVE = (
    "head cut off, cropped head, head out of frame, headless torso, "
    "faceless body, forehead cut off, chin cut off"
)

# 後ろ姿で顔が見えない崩れ（実機: コマ1が後ろ姿になり誰か分からない）。
# 後ろ姿が演出として明示されたコマだけ例外にする。
BACK_VIEW_NEGATIVE = (
    "back view, from behind, back of the head, face hidden, "
    "turned away from viewer, looking away"
)

_BACK_VIEW_MARKERS = ("後ろ姿", "後姿", "背中", "背を向け", "うしろ姿")


def wants_back_view(panel: dict) -> bool:
    """後ろ姿が演出として明示されたコマか。明示がなければ顔を見せる。"""
    if str(panel.get("composition", "")) == "back_view":
        return True
    text = " ".join(str(panel.get(key, "") or "") for key in
                    ("action", "scene", "expression"))
    if any(marker in text for marker in _BACK_VIEW_MARKERS):
        return True
    description = str(panel.get("image_description_en", "") or "").lower()
    return "from behind" in description or "back view" in description


def face_visible_phrase(panel: dict) -> str:
    """人物コマで顔を見せる指定。後ろ姿・小物寄り・風景では付けない。"""
    if not panel.get("characters"):
        return ""
    if str(panel.get("composition", "")) in {
            "detail", "object_closeup", "scenery", "establishing"}:
        return ""
    if wants_back_view(panel):
        return ""
    return "faces visible, three-quarter view"


def composition_negative(panel: dict) -> str:
    composition = str(panel.get("composition", ""))
    specific = COMPOSITION_NEGATIVE.get(composition, "")
    if composition in {"detail", "object_closeup"}:
        return specific
    parts = [GLOBAL_COMPOSITION_NEGATIVE, specific]
    if panel.get("characters"):
        parts.append(NO_PEOPLE_NEGATIVE)
        parts.append(HEAD_CROP_NEGATIVE)
        if not wants_back_view(panel):
            parts.append(BACK_VIEW_NEGATIVE)
    return ", ".join(v for v in parts if v)

def _import_sibling(name):
    """相対import。CLIとして直接実行された場合は同フォルダから読み込む。

    image_generate.py はサブプロセスとして直接実行されるため、
    from .consistency のような相対importは失敗する。例外で握り潰すと
    キャラ固定ブロックが丸ごと消える（実機で確認した根本原因）。
    """
    try:
        import importlib
        return importlib.import_module("." + name, __package__)
    except Exception:
        pass
    # CLI直接実行時: 同フォルダをパッケージとして登録してから読む。
    # layout.py のように相対import（from .lettering）を持つモジュールを
    # 単体で読むと失敗し、frame_aspects が空になって全コマ正方形生成
    # →配置切り抜きで人物が切れる（実機コマ1の根本原因）。
    import importlib.util
    import sys
    import types
    package_name = "_manga_app_siblings"
    package = sys.modules.get(package_name)
    if package is None:
        package = types.ModuleType(package_name)
        package.__path__ = [str(Path(__file__).resolve().parent)]
        sys.modules[package_name] = package
    full_name = package_name + "." + name
    if full_name in sys.modules:
        return sys.modules[full_name]
    path = Path(__file__).with_name(name + ".py")
    spec = importlib.util.spec_from_file_location(full_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[full_name] = module
    spec.loader.exec_module(module)
    return module


def select_panels(
    panels: list,
    panel_no: Optional[Union[int, List[int]]] = None,
) -> list:
    if panel_no is None:
        return list(enumerate(panels, start=1))
    panel_numbers = [panel_no] if isinstance(panel_no, int) else panel_no
    selected = []
    for selected_no in panel_numbers:
        if selected_no < 1 or selected_no > len(panels):
            raise ValueError("Panel number is outside the scenario")
        if selected_no not in [panel_no for panel_no, _ in selected]:
            selected.append((selected_no, panels[selected_no - 1]))
    return selected


# SDXL系が得意な解像度バケット（64の倍数）。コマ枠の縦横比に最も近いものを選ぶ。
# 正方形固定だと横長・縦長コマで余白が出て、実効解像度と構図が崩れる。
IMAGE_SIZE_BUCKETS = [
    (1024, 576), (1024, 640), (960, 704), (896, 768), (832, 832),
    (768, 896), (704, 960), (640, 1024), (576, 1024),
]


def panel_image_size(frame_width: float, frame_height: float) -> tuple:
    """コマ枠の縦横比に最も近い生成解像度を返す。"""
    if not frame_width or not frame_height:
        return (832, 832)
    target = frame_width / frame_height
    return min(IMAGE_SIZE_BUCKETS, key=lambda size: abs(size[0] / size[1] - target))


def frame_aspects_for_pages(pages: list) -> dict:
    """全ページ通しのコマ番号 -> (枠幅, 枠高さ)。テンプレートはコマ数から決める。"""
    try:
        _layout = _import_sibling("layout")
        TEMPLATES, choose_template = _layout.TEMPLATES, _layout.choose_template
        reshape_frames = _layout.reshape_frames
        weighted_frames = _layout.weighted_frames
        frames_for_proposal = _layout.frames_for_proposal
    except Exception:
        return {}
    aspects = {}
    offset = 0
    for page in pages or []:
        panels = page.get("panels", []) if isinstance(page, dict) else []
        if not panels:
            continue
        try:
            template_id = choose_template(len(panels))
            frames = TEMPLATES[template_id]
            # 生成後のレイアウトと同じ枠で生成する。形変更を生成後に
            # 行うと切り抜きで劣化するため、生成前に確定させる。
            # 選択済みのレイアウト案があればその枠、なければ従来どおり。
            proposal = page.get("layout_proposal", "") if isinstance(page, dict) else ""
            if proposal in ("A", "B", "C"):
                frames = frames_for_proposal(panels, template_id, proposal)
            elif template_id.startswith("dynamic-"):
                frames = weighted_frames(reshape_frames(frames, panels), panels)
        except Exception:
            offset += len(panels)
            continue
        for index, frame in enumerate(frames[:len(panels)], start=1):
            aspects[offset + index] = (frame.width, frame.height)
        offset += len(panels)
    return aspects


def _request_translation_json(
    prompt: str,
    ollama_url: str,
    model: str,
    timeout: int = 300,
    temperature: float = 0,
) -> dict:
    try:
        response = requests.post(
            ollama_url.rstrip("/") + "/api/generate",
            json={
                "model": model,
                "prompt": prompt,
                "stream": False,
                "format": "json",
                "keep_alive": 0,
                "options": {"temperature": temperature},
            },
            timeout=timeout,
        )
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError("Ollamaの応答形式が正しくありません")
        translated = json.loads(body.get("response", ""))
        if not isinstance(translated, dict):
            raise ValueError("画像描写の英訳結果がオブジェクトではありません")
        return translated
    except json.JSONDecodeError as error:
        raise ValueError(
            "画像描写の英訳結果が正しいJSONではありません: {}".format(error)
        ) from error
    except requests.RequestException as error:
        raise RuntimeError(
            "画像描写の英訳でOllamaに接続できません: {}".format(error)
        ) from error
    except (TypeError, ValueError) as error:
        raise ValueError(
            "画像描写の英訳結果が正しいJSONではありません: {}".format(error)
        ) from error


def translate_work_for_images(
    work: dict,
    ollama_url: Optional[str] = None,
    model: Optional[str] = None,
) -> dict:
    translated_work = json.loads(json.dumps(work, ensure_ascii=False))
    scenario = translated_work.get("scenario_json", {})
    _pages = scenario.get("pages", [])
    _panels = [p for page in _pages for p in page.get("panels", [])]
    if (_panels and scenario.get("character_designs")
            and all(str(p.get("image_description_en", "")).strip() for p in _panels)):
        # 英訳済みなら再英訳しない。再生成のたびに言い回しが変わって
        # 顔・服装がドリフトするのを防ぐ。
        return translated_work
    pages = scenario.get("pages", [])
    if not pages or not pages[0].get("panels"):
        raise ValueError("画像生成用のコマがありません")
    all_panels = [panel for page in pages for panel in page.get("panels", [])]

    character_sheet = translated_work.get("characters_json") or []
    if isinstance(character_sheet, str):
        character_sheet = json.loads(character_sheet)
    if not isinstance(character_sheet, list):
        raise ValueError("キャラクター設定の形式が正しくありません")

    cast_names = []
    all_panels = []
    for page in pages:
        all_panels.extend(page.get("panels", []))
    for panel in all_panels:
        for character in panel.get("characters", []):
            if character not in cast_names:
                cast_names.append(character)

    # provisional（設定画生成用にキャラ案から補完した仮設計）は固定扱いしない。
    # 英訳結果で正式な設計に置き換える。
    fixed_designs = [
        design for design in (scenario.get("character_designs") or [])
        if isinstance(design, dict) and not design.get("provisional")
    ]
    source = {
        "cast_names": cast_names,
        "character_sheet": character_sheet,
        "fixed_character_designs": fixed_designs,
        "panels": [
            {
                "characters": panel.get("characters", []),
                "scene": panel.get("scene", ""),
                "action": panel.get("action", ""),
                "expression": panel.get("expression", ""),
                "composition": CAMERA_COMPOSITIONS.get(
                    panel.get("composition", ""),
                    panel.get("composition", ""),
                ),
            }
            for panel in all_panels
        ],
    }
    prompt = (
        "Translate the Japanese visual descriptions below into concise, natural English "
        "for an anime image model. Preserve every named character and action; do not add "
        "objects, events, people, or animals that are not stated. For each panel, combine "
        "scene, characters, action, expression, composition, and the matching cast designs "
        "into one or two clear sentences describing one scene. Treat composition as a "
        "required camera-framing instruction and preserve its intended angle and shot size. "
        "Use the exact original character names from character_sheet. In panel descriptions, "
        "refer to characters by name only and do not repeat their hairstyle, clothing, or eye "
        "color; appearance is injected separately as fixed tags. "
        "Mention every listed "
        "character once and include all specified expressions. "
        "Do not describe a character sheet, lineup, or multiple poses. Translate character "
        "attributes faithfully. For "
        "each cast name, return the exact original name, a clear English role/name, and "
        "one consistent English visual design containing appearance only (hair, clothes, "
        "fur, markings, or eye color; never actions, poses, expressions, or personality). "
        "Use supplied attributes; if none are "
        "supplied, choose a simple, distinctive design (hair, clothes, and eye color for people; fur "
        "pattern for animals) fitting that character and reuse it for every panel. If fixed_character_designs "
        "are supplied, copy each design exactly without changing it. Avoid "
        "inferring body type, ethnicity, or other sensitive traits. Do not invent extra "
        "cast members. Return JSON only with this "
        "exact shape: "
        '{"cast":[{"name":"original cast name","name_en":"English name or role",'
        '"design":"consistent English design"}],'
        '"panels":[{"description":"English visual description"}]}\n'
        "Input: " + json.dumps(source, ensure_ascii=False)
    )
    ollama_url = ollama_url or os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
    model = model or os.getenv("OLLAMA_MODEL", "qwen3:14b")
    # LLM英訳はコマ数を落とすことがある。件数が合うまで最大3回まで再試行する。
    translated = {}
    for attempt in range(3):
        # 温度0の決定的な失敗を避けるため、再試行では温度を上げる
        translated = _request_translation_json(
            prompt, ollama_url, model, temperature=0.3 * attempt)
        panels_check = translated.get("panels")
        if (isinstance(panels_check, list)
                and len(panels_check) == len(all_panels)
                and all(isinstance(item, dict)
                        and isinstance(item.get("description"), str)
                        and re.search(r"[A-Za-z]", item["description"])
                        for item in panels_check)):
            break

    returned_cast = translated.get("cast", [])
    panel_descriptions = translated.get("panels")
    if not isinstance(fixed_designs, list):
        raise ValueError("画像描写の英訳でキャラクター設定が欠落しました")
    if not isinstance(returned_cast, list):
        returned_cast = []
    fixed_by_name = {}
    for item in fixed_designs:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not isinstance(item.get("name_en"), str)
            or not re.search(r"[A-Za-z]", item["name_en"])
            or not isinstance(item.get("design"), str)
            or not re.search(r"[A-Za-z]", item["design"])
            or not item["design"].strip()
        ):
            raise ValueError("保存済みキャラクター設定の形式が正しくありません")
        fixed_by_name[item["name"]] = item

    def valid_design(item):
        return (
            isinstance(item, dict)
            and isinstance(item.get("name_en"), str)
            and re.search(r"[A-Za-z]", item["name_en"])
            and isinstance(item.get("design"), str)
            and re.search(r"[A-Za-z]", item["design"])
            and item["design"].strip()
        )

    cast_designs = list(fixed_designs)
    missing_names = []
    for cast_name in cast_names:
        if cast_name in fixed_by_name:
            continue
        matching = next(
            (
                item
                for item in returned_cast
                if isinstance(item, dict) and item.get("name") == cast_name
            ),
            None,
        )
        if matching is None and len(returned_cast) == len(cast_names):
            matching = returned_cast[cast_names.index(cast_name)]
        if valid_design(matching):
            cast_designs.append({**matching, "name": cast_name})
        else:
            missing_names.append(cast_name)

    if missing_names:
        missing_profiles = [
            {
                key: item.get(key, "")
                for key in ("name", "role_label", "hairstyle", "clothing", "visual_design")
            }
            for item in character_sheet
            if isinstance(item, dict) and item.get("name") in missing_names
        ]
        previous_missing_cast = [
            item
            for item in returned_cast
            if isinstance(item, dict) and item.get("name") in missing_names
        ]
        retry_prompt = (
            "The previous cast list was incomplete. Return JSON only with a cast array "
            "containing exactly one entry for every original name below, in the same order. "
            "Copy each original Japanese name exactly into name. Do not omit, translate, "
            "or rename any character. Each entry must include an English name_en and a "
            "distinctive appearance-only English design. Output format: "
            '{"cast":[{"name":"original name","name_en":"English name",'
            '"design":"hair, clothing, eye color or fur pattern"}]}\n'
            "Missing original names and character attributes: "
            + json.dumps({
                "missing_names": missing_names,
                "character_profiles": missing_profiles,
                "previous_entries": previous_missing_cast,
            }, ensure_ascii=False)
        )
        retry_translation = _request_translation_json(
            retry_prompt,
            ollama_url,
            model,
        )
        retry_cast = retry_translation.get("cast", [])
        if not isinstance(retry_cast, list):
            retry_cast = []
        unresolved = []
        for index, cast_name in enumerate(missing_names):
            matching = next(
                (
                    item
                    for item in retry_cast
                    if isinstance(item, dict) and item.get("name") == cast_name
                ),
                None,
            )
            if matching is None and len(retry_cast) == len(missing_names):
                matching = retry_cast[index]
            if valid_design(matching):
                cast_designs.append({**matching, "name": cast_name})
            else:
                unresolved.append(cast_name)
        if unresolved:
            raise ValueError(
                "画像描写の英訳でキャラクター設定が欠落しました: {}".format(
                    "、".join(unresolved)
                )
            )
    scenario["character_designs"] = ensure_must_keep(cast_designs)
    if (
        not isinstance(panel_descriptions, list)
        or len(panel_descriptions) != len(all_panels)
        or not all(
            isinstance(item, dict)
            and isinstance(item.get("description"), str)
            and re.search(r"[A-Za-z]", item["description"])
            and item["description"].strip()
            for item in panel_descriptions
        )
    ):
        raise ValueError("画像描写の英訳でコマ情報が欠落しました")

    cast_by_name = {item["name"]: item for item in cast_designs}
    for panel, translated_panel in zip(all_panels, panel_descriptions):
        description = translated_panel["description"].strip()
        for character in panel.get("characters", []):
            cast_member = cast_by_name.get(character)
            if not cast_member:
                continue
            name_en = cast_member["name_en"].strip()
            # 設計文は固定ブロック側で短いタグ列として注入する。描写にも
            # 括弧で設計全文を入れると三重注入になり複数キャラコマが崩壊する。
            pattern = re.compile(
                r"\b(?:the\s+)?{}\b".format(re.escape(name_en)),
                flags=re.IGNORECASE,
            )
            if not pattern.search(description):
                description += " The {} is also visible.".format(name_en)
        panel["image_description_en"] = description
    return translated_work


def _block_gender(block: str) -> str:
    # 固定ブロック先頭はLoRAトリガーの場合があるため、全セグメントから探す。
    # 先頭だけ見ると人数句へ性別タグが出ず、性別は構図句の後ろに埋もれる。
    for segment in str(block or "").split(","):
        tag = segment.strip()
        if tag in ("1boy", "1girl"):
            return tag
    return ""


def _character_count_phrase(panel: dict, fixed_blocks=None) -> str:
    count = len([c for c in (panel.get("characters") or []) if str(c).strip()])
    if count == 1:
        # 単独コマは性別タグを人数句にも入れて前方で固定する。
        gender = next((_block_gender(b) for b in (fixed_blocks or [])
                       if _block_gender(b)), "")
        return "solo, {}".format(gender) if gender else "solo"
    if count == 2:
        # Illustrious系は "1boy and 1girl, couple" 形式が人数を守りやすい。
        genders = [g for g in (_block_gender(b) for b in (fixed_blocks or [])) if g]
        if len(genders) == 2:
            return "{} and {}, couple, two people only".format(*genders)
        return "two people only"
    if count >= 3:
        return "exactly {} characters".format(count)
    return ""


def strip_design_parentheticals(description: str) -> str:
    """旧英訳が名前の直後に括弧で入れた設計全文を取り除く。

    設計は固定ブロックの短いタグ列で注入するため、描写側の重複は
    トークンを圧迫し複数キャラコマの群衆化・顔タイル化を招く。
    """
    return re.sub(r"\s*\([^()]{25,}\)", "", str(description or "")).strip()


# CLIPの77トークンに収める語数上限。実機で85語=130トークンとなり
# 後半（場面描写）が切れた。語数×約1.3トークンとして56語で約73。
PROMPT_WORD_BUDGET = 58

# 予算超過時に使う短い構図句。意味は CAMERA_COMPOSITIONS と同じで、
# トークンを固定ブロックと描写へ回す。
COMPACT_CAMERA_COMPOSITIONS = {
    "wide_shot": "medium shot, large foreground character, upper body, heads inside frame",
    "medium_shot": "medium shot, upper body, heads inside frame",
    "close_up_eyes": "bust portrait, head and shoulders, full face",
    "low_angle": "slight low angle, medium shot",
    "high_angle": "slight high angle, medium shot",
    "action_blur": "medium shot, gentle motion",
    "over_shoulder": "medium shot, facing each other",
    "dutch_angle": "medium shot, tilted angle",
    "detail": "medium close-up, hands and faces",
}

_HAIR_PHRASE_RE = re.compile(
    r"\b(?:with\s+|her\s+|his\s+)?"
    r"(?:white|black|blonde|blond|silver|pink|brown|dark|light|"
    r"light-toned|dark-toned|medium-toned|medium-dark-toned)\s+"
    r"(?:long\s+|short\s+|medium\s+|straight\s+|wavy\s+|curly\s+)?hair\b",
    re.I,
)


def _sanitize_description(description: str, fixed_blocks) -> str:
    """描写側の髪指定と名前を固定ブロックへ寄せる。

    英訳描写が「黒髪の女性」のように固定ブロックと逆の髪を書くと、
    明暗入れ替わりの直接原因になる（実機コマ3）。髪は固定ブロック
    だけを正とし、描写からは髪句を落とす。名前はモデルが知らない
    語でトークンを浪費するため、性別名詞へ置き換えて動作と結び付ける。
    """
    result = str(description or "")
    # 描写冒頭のショット指定（Medium wide shot of ...）は構図句と競合し、
    # 横長枠で人物が小さくなって顔なし候補が増えた。構図は固定側を正とする。
    result = re.sub(
        r"^\s*(?:medium\s+wide|wide|medium|full[- ]body|long)\s+shot\s+of\s+",
        "", result, flags=re.I)
    if not fixed_blocks:
        return result.strip(" ,")
    result = _HAIR_PHRASE_RE.sub("", result)
    for block in fixed_blocks:
        segments = [s.strip() for s in block.split(",") if s.strip()]
        gender = next((s for s in segments if s in ("1boy", "1girl")), "")
        # 名前は性別タグの次に置かれる（build_character_block の並び）。
        name = ""
        if gender and len(segments) > 1:
            candidate = segments[segments.index(gender) + 1]
            if "hair" not in candidate and "(" not in candidate:
                name = candidate
        if name and gender:
            noun = "the boy" if gender == "1boy" else "the girl"
            result = re.sub(r"\b{}\b".format(re.escape(name)), noun,
                            result, flags=re.I)
    result = re.sub(r"\s{2,}", " ", result)
    result = re.sub(r"\s+([,.])", r"\1", result)
    return result.strip(" ,")


def _compact_block(block: str) -> str:
    """固定ブロックを性別・髪・服装中心に詰める（名前と目タグを落とす）。"""
    segments = [s.strip() for s in block.split(",") if s.strip()]
    kept = []
    for segment in segments:
        lowered = segment.lower()
        if "eyes" in lowered or "eye color" in lowered:
            continue
        # 名前（性別タグ直後の素の語）はモデルが知らないので落とす。
        if kept and kept[-1] in ("1boy", "1girl") and "(" not in segment \
                and "hair" not in lowered and len(segment.split()) <= 2:
            continue
        kept.append(segment)
    return ", ".join(kept[:4])


def _truncate_words(text: str, max_words: int) -> str:
    words = str(text or "").split()
    if len(words) <= max_words:
        return str(text or "")
    cut = words[:max(0, max_words)]
    while cut and cut[-1].strip(",.").lower() in (
            "and", "with", "the", "a", "an", "of", "to", "in", "at",
            "her", "his", "their"):
        cut.pop()
    return " ".join(cut).rstrip(",.")


def build_panel_prompt(panel: dict, stage: str = "final", bible: dict = None, mode: str = "monochrome") -> str:
    description = strip_design_parentheticals(panel.get("image_description_en"))
    if not description:
        raise ValueError("画像生成前にコマ描写を英訳してください")
    if stage not in STAGE_CONFIG:
        raise ValueError("画像生成段階はrough/draft/line/finalにしてください")
    style = STAGE_CONFIG[stage]["style"]
    if mode == "color":
        style = style.replace("monochrome ", "").replace("smooth gray tone shading", "soft cel shading")
    elif mode != "monochrome":
        raise ValueError("MANGA_COLOR_MODEはmonochromeかcolorにしてください")
    fixed_blocks = []
    if bible:
        try:
            fixed_blocks = _import_sibling("consistency").panel_prompt_blocks(panel, bible)["positive_blocks"]
        except Exception:
            fixed_blocks = []
    if mode == "monochrome":
        # 髪色タグはコマごとに明暗が揺れる。固定ブロックと描写の両方を
        # 明度指定へ変換し、単独コマと複数コマの髪トーンを揃える。
        try:
            consistency = _import_sibling("consistency")
            tone = consistency.monochrome_tone_text
            strong = consistency.strong_hair_tone_text
            fixed_blocks = [strong(tone(block)) for block in fixed_blocks]
            description = strong(tone(description))
        except Exception:
            pass
    # 描写側の髪指定が固定ブロックと逆だと明暗が入れ替わる。
    # 髪は固定ブロックだけを正とし、名前は性別名詞へ寄せる。
    description = _sanitize_description(description, fixed_blocks)
    # キャラLoRA学習済みならトリガーを固定ブロック先頭へ入れる。
    # トリガーは不変要素（髪明度・性別）と結び付けて学習してあるため、
    # 2人コマの明暗・性別入れ替わりを生成側で抑える狙い。
    trigger_map_text = os.environ.get("MANGA_LORA_TRIGGERS", "")
    if trigger_map_text and fixed_blocks:
        try:
            character_lora = _import_sibling("character_lora")
            fixed_blocks = character_lora.inject_triggers(
                fixed_blocks, panel.get("characters") or [],
                character_lora.parse_trigger_map(trigger_map_text))
        except Exception:
            pass
    # SDXLのCLIPは約77トークンで切れるため、人数・キャラ固定・場面描写を先頭に置き、
    # 定型の品質指示は短く後段へ回す。
    try:
        expression = _import_sibling("scene_tags").expression_prompt(panel)
    except Exception:
        expression = ""
    head_parts = [
        _character_count_phrase(panel, fixed_blocks),
        CAMERA_COMPOSITIONS.get(panel.get("composition", ""), ""),
        face_visible_phrase(panel),
        expression,
    ]
    # 定型句は重複を落として短くする。品質タグとモノクロ指定は
    # style 側と重なるため入れず、トークンを固定・描写へ回す。
    if stage == "final" and mode == "monochrome":
        style = "monochrome, grayscale, Japanese manga ink style, smooth gray tones, no color"
    parts = [
        *head_parts,
        *fixed_blocks,
        description,
        style,
        "single panel, one single scene, five natural fingers, no text, no speech bubbles",
        "negative space in the upper corner",
    ]
    prompt = ", ".join(value for value in parts if value)
    # CLIPの77トークン制限を超えると後半が切れる（実機: 85語のプロンプトが
    # 130トークンになり場面描写が切れた）。語数×約1.3がトークン数の目安。
    # 予算（58語、約75トークン）を超えたら圧縮形へ切り替える: 短い構図句・名前と
    # 目タグを落とした固定ブロック・短い定型句にし、描写は残り予算まで
    # 詰める。2人コマでも人数・性別と髪の結び付き・描写を切らさない。
    if len(prompt.split()) > PROMPT_WORD_BUDGET:
        count_phrase = _character_count_phrase(panel, fixed_blocks)
        if count_phrase.endswith(", two people only"):
            count_phrase = count_phrase[: -len(", two people only")]
        compact_head = [
            count_phrase,
            COMPACT_CAMERA_COMPOSITIONS.get(
                panel.get("composition", ""),
                CAMERA_COMPOSITIONS.get(panel.get("composition", ""), "")),
            "faces visible" if face_visible_phrase(panel) else "",
            expression.split(",")[0] if expression else "",
        ]
        compact_blocks = [_compact_block(block) for block in fixed_blocks]
        compact_tail = (
            "single panel, monochrome, Japanese manga ink style, no text"
            if mode == "monochrome" else
            "single panel, full color anime, no text"
        )
        fixed_words = len(", ".join(
            value for value in [*compact_head, *compact_blocks, compact_tail]
            if value).split())
        # 描写は1文目を優先し、残り予算（最低10語）まで詰める。
        first_sentence = description.split(". ")[0]
        desc_budget = max(10, PROMPT_WORD_BUDGET - fixed_words)
        compact_description = _truncate_words(first_sentence, desc_budget)
        prompt = ", ".join(value for value in [
            *compact_head,
            *compact_blocks,
            compact_description,
            compact_tail,
        ] if value)
    return prompt


def ensure_must_keep(designs: list) -> list:
    """must_keepが空のキャラ設計に、design冒頭から固定要素を補う。

    空のままだと固定ブロックが弱く、髪型・服装がコマごとに変わる。
    """
    result = []
    for design in designs or []:
        if not isinstance(design, dict):
            continue
        item = dict(design)
        if not str(item.get("must_keep", "")).strip():
            clauses = [c.strip() for c in str(item.get("design", "")).split(",") if c.strip()]
            item["must_keep"] = ", ".join(clauses[:3])
        result.append(item)
    return result


def previous_stage_image(output_dir, panel_number: int, stage: str, environ=None):
    """前段階の画像パス。あればimg2imgで線を足し、なければNone（txt2img）。

    既定経路（final直接生成）では、過去の多段階生成で残った古い
    line画像を下敷きにしない（ラフ→清書の二重写し・古い構図の
    引き継ぎ要因）。finalで連鎖させる場合は MANGA_STAGE_CHAIN=1
    を明示する。draft/lineは多段階生成の明示指定なので連鎖する。
    連鎖時のstrengthは0.75〜0.8（下敷きの二重写しを避ける）。
    """
    environ = os.environ if environ is None else environ
    if stage == "final" and str(environ.get("MANGA_STAGE_CHAIN", "")).strip() not in {"1", "true", "yes"}:
        return None
    prev = STAGE_CONFIG.get(stage, {}).get("prev")
    if not prev:
        return None
    path = Path(output_dir) / "panel-{}{}.png".format(
        panel_number, STAGE_CONFIG[prev]["suffix"])
    return path if path.exists() else None


def guidance_scale(environ=None) -> float:
    """CFG。既定6.0、MANGA_GUIDANCE_SCALEで3〜12に調整して比較できる。"""
    environ = os.environ if environ is None else environ
    try:
        value = float(environ.get("MANGA_GUIDANCE_SCALE", "6.0"))
    except (TypeError, ValueError):
        value = 6.0
    return max(3.0, min(12.0, value))


def candidate_count(environ=None) -> int:
    """1コマあたりの候補数。速度より完成度の方針で複数候補から選ぶ。

    MANGA_CANDIDATES（既定1、1〜6に丸める）。候補はseedをずらして
    生成し、幾何監査と顔数一致で最も崩れの少ないものを採用する。
    """
    environ = os.environ if environ is None else environ
    try:
        count = int(environ.get("MANGA_CANDIDATES", "1"))
    except (TypeError, ValueError):
        count = 1
    return max(1, min(6, count))


def hires_config(environ=None) -> dict:
    """hires方式の設定: 等倍生成→img2imgで拡大して線を足す。

    1.5倍直接生成はSDXLネイティブ（約1MP）を超えて構図が崩れた
    （実機: 巨大髪・人物極小・分割画面化）。等倍で構図を確定し、
    採用候補だけを低denoiseのimg2imgで拡大する方が構図を保てる。
    MANGA_HIRES=0で無効、MANGA_HIRES_SCALE（旧MANGA_IMAGE_SIZE_SCALE
    でも可、1.0〜1.5）、MANGA_HIRES_DENOISE（0.1〜0.6、既定0.35）。
    """
    environ = os.environ if environ is None else environ
    enabled = str(environ.get("MANGA_HIRES", "1")).strip().lower() not in {
        "0", "false", "no", "off"}
    try:
        scale = float(environ.get(
            "MANGA_HIRES_SCALE",
            environ.get("MANGA_IMAGE_SIZE_SCALE", "1.5")))
    except (TypeError, ValueError):
        scale = 1.5
    try:
        denoise = float(environ.get("MANGA_HIRES_DENOISE", "0.35"))
    except (TypeError, ValueError):
        denoise = 0.35
    return {
        "enabled": enabled,
        "scale": max(1.0, min(1.5, scale)),
        "denoise": max(0.1, min(0.6, denoise)),
        "steps": 40,
    }


def hires_target_size(width: int, height: int, scale: float) -> tuple:
    """hires拡大後のサイズ（8の倍数）。"""
    return (max(64, int(width * scale) // 8 * 8),
            max(64, int(height * scale) // 8 * 8))


def face_detail_config(environ=None) -> dict:
    """ADetailer方式（顔だけ切り抜いて描き直す）の設定。

    MANGA_FACE_DETAIL=0で無効、MANGA_FACE_DETAIL_DENOISE
    （0.1〜0.6、既定0.35）。切り抜きは768pxへ拡大して描き直す。
    """
    environ = os.environ if environ is None else environ
    enabled = str(environ.get("MANGA_FACE_DETAIL", "1")).strip().lower() not in {
        "0", "false", "no", "off"}
    try:
        denoise = float(environ.get("MANGA_FACE_DETAIL_DENOISE", "0.35"))
    except (TypeError, ValueError):
        denoise = 0.35
    return {
        "enabled": enabled,
        "denoise": max(0.1, min(0.6, denoise)),
        "steps": 30,
        "size": 768,
    }


def should_accept_refined(before_score, after_score, tolerance: float = 5.0) -> bool:
    """hires/顔描き直しの採用判定。採点が大きく下がったら差し戻す。"""
    if before_score is None or after_score is None:
        return True
    return after_score >= before_score - tolerance


# 候補採点で幾何監査の警告コードにかける減点。
CANDIDATE_AUDIT_PENALTIES = {
    "split_face": 45,
    "split_screen": 45,
    "no_face": 50,
    "face_cropped": 35,
    "extreme_closeup": 45,
    "too_many_faces": 30,
    "ghost_double": 45,
    "tiny_face": 40,
    "wavy_collapse": 50,
    "stripe_collapse": 50,
    "oversized_face": 40,
    "hair_mass": 40,
}


HAIR_TONE_TARGETS = {"light": 190, "medium": 130, "dark": 70}


def hair_tone_penalty(image, boxes, prompt: str = ""):
    """髪の明度が固定タグ（light/dark-toned hair）と合うか測る。

    顔ボックス上部（髪が写る帯）の中央値輝度を目標明度と比べる。
    明暗両方のキャラがいるコマは、顔ごとの輝度を並べて照合する。
    戻り値: (減点, 顔ごとの髪輝度リスト)
    """
    tones = re.findall(r"(light|medium|dark)-toned[^,]*hair", prompt or "")
    # 強い語へ置換した髪タグ（white hair / black hair）も明度として拾う。
    for word, tone_name in (("white", "light"), ("black", "dark")):
        tones += [tone_name] * len(re.findall(
            r"\b{}\s+(?:long\s+|short\s+|medium\s+|straight\s+|wavy\s+|curly\s+)?hair\b".format(word),
            prompt or "", flags=re.I))
    if not tones or not boxes:
        return 0.0, []
    gray = image.convert("L")
    width, height = gray.size
    means = []
    for x0, y0, x1, y1 in boxes:
        w, h = x1 - x0, y1 - y0
        left = max(0, int(x0 - 0.15 * w))
        right = min(width, int(x1 + 0.15 * w))
        top = max(0, int(y0 - 0.45 * h))
        bottom = min(height, int(y0 + 0.25 * h))
        if right <= left or bottom <= top:
            continue
        crop = gray.crop((left, top, right, bottom))
        pixels = sorted(crop.getdata())
        # 髪帯には背景も入る。中央値だと明るい背景の暗髪コマが
        # 全候補40点減点に張り付いた。明暗両方向の四分位も測り、
        # 目標に近い側で照合する（背景汚染に強い）。
        means.append((pixels[len(pixels) // 4],
                      pixels[len(pixels) // 2],
                      pixels[3 * len(pixels) // 4]))
    if not means:
        return 0.0, []
    targets = sorted(HAIR_TONE_TARGETS[t] for t in tones)
    # 顔ごとに、目標明度に最も近い四分位で照合する。
    observed = sorted(
        min(band, key=lambda v: abs(v - (targets[0] if len(targets) == 1 else 130)))
        if len(targets) == 1 else band[1]
        for band in means)
    pairs = []
    for i, value in enumerate(observed):
        target = targets[min(i, len(targets) - 1)] if len(targets) > 1 else targets[0]
        pairs.append(abs(value - target))
    # 最大40点級。平均だけでなく最悪のずれも効かせる（明暗両キャラの
    # コマで両者とも暗髪だと平均では薄まり、候補間の差が出なかった）。
    average = sum(pairs) / len(pairs)
    penalty = min(40.0, (average + max(pairs)) / 2.0 / 2.5)
    # 明暗両キャラのコマで両者とも中間グレーに寄ると、目標との差は
    # 中程度でも明暗の区別が消える（2ページ目で男性の髪が灰色化）。
    # 観測した髪輝度の開きが小さい候補へ追加減点する。
    if len(set(tones)) > 1 and len(observed) > 1:
        spread = max(observed) - min(observed)
        if spread < 60:
            penalty = min(50.0, penalty + (60 - spread) / 4.0)
    return penalty, [band[1] for band in means]


_HAIR_SPEC_RE = re.compile(
    r"\b(white|black|light-toned|dark-toned|medium-dark-toned|medium-toned)"
    r"\s+(long|short|medium)?\s*(?:straight\s+|wavy\s+|curly\s+)?hair\b",
    re.I,
)
_HAIR_LENGTH_RANK = {"long": 3, "medium": 2, "short": 1}
_HAIR_TONE_NAME = {
    "white": "light", "light-toned": "light",
    "black": "dark", "dark-toned": "dark", "medium-dark-toned": "dark",
    "medium-toned": "medium",
}


def hair_specs(prompt: str = "") -> list:
    """プロンプトから (明度, 長さランク) の組を重複なしで拾う。"""
    # 同じ明度で長さ指定あり・なしが混ざる（white long hair と
    # white hair）。明度ごとに最も長い指定を採用して1組にまとめる。
    by_tone = {}
    for tone_word, length in _HAIR_SPEC_RE.findall(prompt or ""):
        tone = _HAIR_TONE_NAME[tone_word.lower()]
        rank = _HAIR_LENGTH_RANK.get((length or "").lower(), 2)
        by_tone[tone] = max(rank, by_tone.get(tone, 0))
    return list(by_tone.items())


def _hair_extent(gray, box) -> float:
    """顔の両脇・顎下の描き込み密度。ロングヘアほど高くなる手がかり。

    髪の毛束は輪郭線を作るため、顔の横から顎下へ伸びる帯の
    輝度勾配密度で髪の長さを近似する。明暗どちらでも効く。
    """
    width, height = gray.size
    x0, y0, x1, y1 = box
    w, h = max(1.0, x1 - x0), max(1.0, y1 - y0)
    densities = []
    for left, right in ((x0 - 0.45 * w, x0 - 0.05 * w),
                        (x1 + 0.05 * w, x1 + 0.45 * w)):
        box_left, box_right = max(0, int(left)), min(width, int(right))
        box_top = max(0, int(y0 + 0.3 * h))
        box_bottom = min(height, int(y1 + 1.1 * h))
        if box_right <= box_left or box_bottom <= box_top:
            continue
        crop = gray.crop((box_left, box_top, box_right, box_bottom))
        if crop.size[0] < 4 or crop.size[1] < 4:
            continue
        if crop.size[0] > 80:
            crop = crop.resize((80, max(4, crop.size[1] * 80 // crop.size[0])))
        pixels = list(crop.getdata())
        cw = crop.size[0]
        edges = sum(
            1 for i, v in enumerate(pixels)
            if i % cw and abs(v - pixels[i - 1]) > 30
        )
        densities.append(edges / max(1, len(pixels)))
    return sum(densities) / len(densities) if densities else 0.0


def _hair_reach(gray, box) -> float:
    """顔脇で髪らしい描き込みが顎下どこまで届くか（顔高さ比）。

    密度だけでは服や背景の描き込みと区別しにくい。ロングヘアは
    顎下1顔高さ以上まで毛束の輪郭が続くため、到達位置も測る。
    """
    width, height = gray.size
    x0, y0, x1, y1 = box
    w, h = max(1.0, x1 - x0), max(1.0, y1 - y0)
    reach = 0.0
    for left, right in ((x0 - 0.45 * w, x0 - 0.05 * w),
                        (x1 + 0.05 * w, x1 + 0.45 * w)):
        box_left, box_right = max(0, int(left)), min(width, int(right))
        box_top = max(0, int(y0 + 0.3 * h))
        box_bottom = min(height, int(y1 + 1.8 * h))
        if box_right <= box_left or box_bottom <= box_top:
            continue
        crop = gray.crop((box_left, box_top, box_right, box_bottom))
        cw, ch = crop.size
        if cw < 4 or ch < 4:
            continue
        pixels = list(crop.getdata())
        for row in range(ch):
            base = row * cw
            edges = sum(1 for i in range(base + 1, base + cw)
                        if abs(pixels[i] - pixels[i - 1]) > 30)
            if edges / max(1, cw - 1) > 0.03:
                reach = max(reach, (box_top + row - y1) / h)
    return reach


def hair_swap_penalty(image, boxes, prompt: str = "") -> float:
    """明暗が男女で入れ替わったコマを検出する。

    髪明度採点は明暗の組で照合するため、明髪ロングの女性と
    暗髪ミディアムの男性が入れ替わっても拾えなかった（実機）。
    明度と長さの組がキャラごとに違う場合だけ、顔ごとの髪輝度と
    髪の伸び（描き込み密度）の順序が指定と逆なら減点する。
    """
    specs = hair_specs(prompt)
    if len(specs) != 2 or len(boxes or []) < 2:
        return 0.0
    # 残像等で顔が3件以上でも、大きい2件が本人の可能性が高い。
    boxes = sorted(boxes, key=lambda b: (b[2]-b[0])*(b[3]-b[1]),
                   reverse=True)[:2]
    (tone_a, len_a), (tone_b, len_b) = specs
    if tone_a == tone_b or len_a == len_b:
        return 0.0
    # 明るい側のキャラの長さランクが、暗い側より大きいか。
    light_len = len_a if tone_a == "light" else len_b
    dark_len = len_b if tone_a == "light" else len_a
    if "light" not in (tone_a, tone_b) or "dark" not in (tone_a, tone_b):
        return 0.0
    _penalty, luminance = hair_tone_penalty(image, boxes, prompt)
    if len(luminance) != 2:
        return 0.0
    # 明暗両キャラ指定なのに両者とも暗い/明るいコマ（実機コマ5型）。
    # 輝度差が小さいため従来は入れ替わり判定をすり抜けていた。
    if max(luminance) < 110 or min(luminance) > 170:
        return 35.0
    if abs(luminance[0] - luminance[1]) < 20:
        return 0.0
    gray = image.convert("L")
    extents = [_hair_extent(gray, box) for box in boxes]
    light_idx = 0 if luminance[0] > luminance[1] else 1
    dark_idx = 1 - light_idx
    # 指定では明髪側が長いのに、実測では暗髪側の方が伸びている等。
    # 実機では入れ替わり候補が選ばれてしまったため、閾値を下げて
    # 減点を重くし、候補選択で確実に退ける。
    reaches = [_hair_reach(gray, box) for box in boxes]
    # 密度と到達位置の両方で逆転していれば確実に入れ替わり。
    # 片方だけでも候補選択で退ける（実機コマ5で35点でも採用された）。
    if light_len > dark_len:
        density_swap = extents[dark_idx] > extents[light_idx] + 0.04
        reach_swap = reaches[dark_idx] > reaches[light_idx] + 0.25
    else:
        density_swap = extents[light_idx] > extents[dark_idx] + 0.04
        reach_swap = reaches[light_idx] > reaches[dark_idx] + 0.25
    if density_swap and reach_swap:
        return 45.0
    if density_swap or reach_swap:
        return 35.0
    return 0.0


def score_candidate_image(image, expected_count: int = 0,
                          composition: str = "", prompt: str = "") -> dict:
    """候補画像を幾何監査と顔数一致で採点する（100点満点）。

    顔検出が使えない環境では顔数判定をせず、分割画面と階調だけ見る。
    髪型そのものの一致は測れないため、崩れの少ない候補を選ぶ仕組み。
    """
    score = 100.0
    warnings = []
    face_count = None
    try:
        lettering = _import_sibling("lettering")
    except Exception:
        lettering = None
    width, height = image.size
    if lettering is not None:
        try:
            for warning in lettering.audit_split_screen(image.convert("RGB")):
                warnings.append(warning)
            for warning in lettering.audit_wavy_collapse(image.convert("RGB")):
                warnings.append(warning)
            for warning in lettering.audit_stripe_collapse(image.convert("RGB")):
                warnings.append(warning)
        except Exception:
            pass
        if lettering.face_detection_available():
            try:
                normalized = lettering.detect_face_boxes(image.convert("RGB"))
            except Exception:
                normalized = []
            face_count = len(normalized)
            boxes = [
                (x0 * width, y0 * height, x1 * width, y1 * height)
                for x0, y0, x1, y1 in normalized
            ]
            for audit in (
                lettering.audit_split_faces(boxes, expected_count, width),
                lettering.audit_no_face(boxes, expected_count, composition),
                lettering.audit_extreme_closeup(boxes, width, height, composition),
                lettering.audit_ghost_double(boxes, expected_count, width),
                lettering.audit_face_cropped(boxes, width, height, composition),
                lettering.audit_tiny_face(
                    boxes, expected_count, width, height, composition),
                lettering.audit_oversized_face(
                    boxes, expected_count, width, height, composition),
                lettering.audit_hair_mass(
                    image, boxes, width, height, composition),
            ):
                warnings.extend(audit)
            if expected_count > 0:
                # 人数不一致は一貫性の前に崩れ。不足・過多とも重く減点。
                score -= 25 * abs(face_count - expected_count)
            tone_penalty, hair_means = hair_tone_penalty(image, boxes, prompt)
            score -= tone_penalty
            swap_penalty = hair_swap_penalty(image, boxes, prompt)
            if swap_penalty:
                score -= swap_penalty
                warnings.append({"code": "hair_swap",
                                 "message": "髪の明暗がキャラ間で入れ替わっている疑い"})
    for warning in warnings:
        score -= CANDIDATE_AUDIT_PENALTIES.get(warning.get("code"), 15)
    # 格子・モアレが強い候補を避ける（screentone指定で実機発生）。
    try:
        grid_penalty = grid_artifact_penalty(image)
        if grid_penalty > 0:
            score -= grid_penalty
            warnings.append({"code": "grid_artifact",
                             "message": "格子状アーティファクトが強い"})
    except Exception:
        pass
    # 階調が潰れた候補（真っ白・真っ黒寄り）を避ける。
    try:
        gray = image.convert("L")
        extrema = gray.getextrema()
        if extrema[1] - extrema[0] < 60:
            score -= 20
            warnings.append({"code": "flat_tone",
                             "message": "階調が潰れている"})
    except Exception:
        pass
    return {
        "score": max(0.0, score),
        "face_count": face_count,
        "warnings": [w.get("code", "") for w in warnings],
        "hair_luminance": locals().get("hair_means", []),
    }


def pixel_face_boxes(boxes, width: int, height: int):
    """顔ボックスをピクセル座標へ。lettering.detect_face_boxesは
    正規化座標(0〜1)を返すが、face_detail_planはピクセル前提。
    変換漏れでplanが常に空になっていた（実機face_detail_plan=0）。
    """
    result = []
    for box in boxes or []:
        x0, y0, x1, y1 = [float(v) for v in box]
        if max(x0, y0, x1, y1) <= 1.5:
            x0, x1 = x0 * width, x1 * width
            y0, y1 = y0 * height, y1 * height
        result.append((x0, y0, x1, y1))
    return result


def face_detail_plan(boxes, width: int, height: int, pad_ratio: float = 0.6):
    """ADetailer方式の土台: 顔ごとに切り抜き範囲と拡大率を決める。

    顔ボックスを pad_ratio 分広げて正方形にし、枠内に収める。
    小さすぎる顔（枠高さ6%未満）と大きすぎる顔（70%超）は対象外。
    戻り値: [{box, crop, upscale}]（cropは元画像座標）。
    """
    plan = []
    for x0, y0, x1, y1 in boxes or []:
        w, h = x1 - x0, y1 - y0
        if h < height * 0.06 or h > height * 0.70 or w <= 0:
            continue
        side = max(w, h) * (1 + 2 * pad_ratio)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        left = max(0.0, min(width - side, cx - side / 2))
        top = max(0.0, min(height - side, cy - side / 2))
        side = min(side, width - left, height - top)
        if side < 64:
            continue
        plan.append({
            "box": (x0, y0, x1, y1),
            "crop": (int(left), int(top), int(left + side), int(top + side)),
            "upscale": round(768 / side, 3),
        })
    return plan


def paste_face_detail(base, detail, crop):
    """描き直した顔切り抜きを、縁をぼかして元画像へ戻す。"""
    from PIL import Image, ImageFilter
    left, top, right, bottom = crop
    size = (right - left, bottom - top)
    patch = detail.convert("RGB").resize(size, Image.Resampling.LANCZOS)
    mask = Image.new("L", size, 0)
    inset = max(4, int(min(size) * 0.08))
    for yy in range(inset, size[1] - inset):
        for xx in range(inset, size[0] - inset):
            mask.putpixel((xx, yy), 255)
    mask = mask.filter(ImageFilter.GaussianBlur(inset / 2))
    result = base.convert("RGB").copy()
    result.paste(patch, (left, top), mask)
    return result


def generate_images_cli():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-json", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--panel-no", type=int, action="append")
    parser.add_argument("--stage", choices=list(STAGES), default="final")
    parser.add_argument("--reference-only", action="store_true",
                        help="コマではなく設定画（参照画像）だけを生成する")
    args = parser.parse_args()

    with open(args.work_json, "r", encoding="utf-8") as handle:
        work = json.load(handle)
    if args.reference_only:
        result = generate_reference_images(work, args.output_dir, args.seed)
        print(json.dumps(result, ensure_ascii=False))
        return
    result = generate_panel_images(
        work,
        args.output_dir,
        args.seed,
        args.panel_no,
        stage=args.stage,
    )
    print(json.dumps(result, ensure_ascii=False))


def parse_lora_paths(environ) -> dict:
    """キャラ別LoRA設定 MANGA_LORA_PATHS（名前:path,名前:path）を読む。

    単一LoRAの MANGA_LORA_PATH は名前なし（""）として扱う。キャラ別が
    指定された場合はそちらを優先する。単一LoRAに2キャラを入れると
    トリガーの弁別が弱く特徴が混ざったため、キャラ別が本命。
    """
    raw = str(environ.get("MANGA_LORA_PATHS", "") or "").strip()
    paths = {}
    for part in raw.split(","):
        part = part.strip()
        if not part or ":" not in part:
            continue
        name, path = part.split(":", 1)
        name, path = name.strip(), path.strip()
        if name and path:
            paths[name] = path
    if paths:
        return paths
    single = str(environ.get("MANGA_LORA_PATH", "") or "").strip()
    return {"": single} if single else {}


def panel_adapter_weights(panel, adapters, base_weight):
    """コマの登場キャラに応じてLoRAアダプタの重みを決める。

    adapters: キャラ名 -> アダプタ名。単独コマはそのキャラだけ base、
    複数コマは登場キャラ全員を base*0.7（混線を抑える）。登場しない
    キャラと風景コマは0。名前なし（単一LoRA）は常時 base。
    """
    characters = [str(c).strip() for c in (panel.get("characters") or [])
                  if str(c).strip()]
    present = [name for name in adapters if name and name in characters]
    weights = {}
    for name, adapter in adapters.items():
        if not name:
            weights[adapter] = base_weight
        elif name in present:
            weights[adapter] = base_weight if len(present) <= 1 \
                else round(base_weight * 0.7, 3)
        else:
            weights[adapter] = 0.0
    return weights


def apply_panel_lora(pipeline, panel, base_weight):
    """パイプラインに読み込み済みのLoRAをコマ用に切り替える。"""
    adapters = getattr(pipeline, "_manga_lora_adapters", None)
    if not adapters or not hasattr(pipeline, "set_adapters"):
        return {}
    weights = panel_adapter_weights(panel, adapters, base_weight)
    pipeline.set_adapters(list(weights), adapter_weights=list(weights.values()))
    return weights


def load_image_pipeline(model_path, torch_dtype, pipeline_class, lora_path="", lora_weight=0.0, image_encoder=None, lora_paths=None):
    """Load a local SDXL checkpoint or Diffusers repository, then optional LoRA."""
    try:
        lora_weight = float(lora_weight)
    except (TypeError, ValueError) as error:
        raise ValueError("MANGA_LORA_WEIGHTは数値で指定してください") from error
    if not 0.0 <= lora_weight <= 1.0:
        raise ValueError("MANGA_LORA_WEIGHTは0から1の範囲で指定してください")
    if lora_weight > 0 and not lora_path and not lora_paths:
        raise ValueError("LoRAを有効にする場合はMANGA_LORA_PATHを指定してください")

    model_path = str(model_path or "").strip()
    if not model_path:
        raise ValueError("MANGA_IMAGE_MODELが空です")
    model_path_obj = Path(model_path).expanduser()
    if model_path_obj.is_file():
        if model_path_obj.suffix.lower() not in {".safetensors", ".ckpt"}:
            raise ValueError("画像モデルのチェックポイントは.safetensorsまたは.ckptにしてください")
        extra = {"image_encoder": image_encoder} if image_encoder is not None else {}
        pipeline = pipeline_class.from_single_file(
            str(model_path_obj), torch_dtype=torch_dtype, **extra
        )
    elif model_path_obj.is_dir() or not model_path.startswith("/"):
        extra = {"image_encoder": image_encoder} if image_encoder is not None else {}
        pipeline = pipeline_class.from_pretrained(
            model_path,
            torch_dtype=torch_dtype,
            use_safetensors=True,
            **extra,
        )
    else:
        raise FileNotFoundError("画像モデルが見つかりません: {}".format(model_path))

    paths = dict(lora_paths) if lora_paths else (
        {"": lora_path} if lora_path else {})
    if paths and lora_weight <= 0:
        # キャラ別LoRA指定時は重み未指定でも既定0.6で有効化する。
        lora_weight = 0.6
    adapters = {}
    for index, (name, path) in enumerate(paths.items()):
        adapter = "yumi" if not name else "lora_{}".format(index)
        pipeline.load_lora_weights(
            path, adapter_name=adapter, **lora_load_kwargs(path))
        adapters[name] = adapter
    if adapters:
        pipeline.set_adapters(
            list(adapters.values()),
            adapter_weights=[lora_weight] * len(adapters))
    pipeline._manga_lora_adapters = adapters
    pipeline._manga_lora_weight = lora_weight
    return pipeline


def lora_load_kwargs(lora_path: str) -> dict:
    """LoRA読み込みの追加引数。

    ディレクトリ指定（自前学習の出力）では、オフライン時にdiffusersが
    weight_name必須になるため、既定のファイル名を明示する。
    """
    path = Path(str(lora_path or "")).expanduser()
    if path.is_dir():
        for name in ("pytorch_lora_weights.safetensors",
                     "pytorch_lora_weights.bin"):
            if (path / name).is_file():
                return {"weight_name": name}
    return {}


def ip_adapter_config(environ) -> Optional[dict]:
    """IP-Adapter設定。環境変数が揃った場合のみ有効。

    MANGA_IP_ADAPTER_PATH: ip-adapter-plus_sdxl_vit-h.safetensors のパス
    MANGA_IP_ADAPTER_ENCODER: CLIP ViT-H image_encoder ディレクトリ
    MANGA_IP_ADAPTER_SCALE: 参照の強さ（既定0.75、0で無効）。
    実機比較（単独コマ同一seed）: 0.4でも髪型は保たれたが0.8の方が
    設定画の髪の形に近かった。0.85超は場面指示を無視し始めるため0.75。
    """
    adapter_path = str(environ.get("MANGA_IP_ADAPTER_PATH", "") or "").strip()
    encoder_path = str(environ.get("MANGA_IP_ADAPTER_ENCODER", "") or "").strip()
    if not adapter_path or not encoder_path:
        return None
    try:
        scale = float(environ.get("MANGA_IP_ADAPTER_SCALE", "0.75"))
    except (TypeError, ValueError) as error:
        raise ValueError("MANGA_IP_ADAPTER_SCALEは数値で指定してください") from error
    if not 0.0 <= scale <= 1.0:
        raise ValueError("MANGA_IP_ADAPTER_SCALEは0から1の範囲で指定してください")
    if scale == 0.0:
        return None
    if not Path(adapter_path).expanduser().is_file():
        raise FileNotFoundError("IP-Adapterが見つかりません: {}".format(adapter_path))
    if not Path(encoder_path).expanduser().is_dir():
        raise FileNotFoundError(
            "IP-Adapterのimage encoderが見つかりません: {}".format(encoder_path))
    return {"adapter_path": adapter_path, "encoder_path": encoder_path, "scale": scale}


def attach_ip_adapter(pipeline, config: dict, torch_dtype, encoder_class=None):
    """パイプラインにIP-Adapter Plus SDXL (ViT-H) を接続する。"""
    adapter = Path(config["adapter_path"]).expanduser()
    # image encoderはパイプライン生成時に渡す（公式手順）。ここで再読込すると
    # sdxl_models/image_encoder（ViT-bigG、Plus用ではない）を拾う恐れがある。
    pipeline.load_ip_adapter(
        str(adapter.parent), subfolder="", weight_name=adapter.name,
        image_encoder_folder=None)
    pipeline.set_ip_adapter_scale(config["scale"])
    return pipeline


def reference_image_for_panel(panel: dict, scenario: dict, output_dir, environ=None):
    """コマの主キャラの設定画（参照画像）パス。無ければNone。

    優先順: character_designs[].reference_image → output_dir/reference-<名前>.png
    → MANGA_REFERENCE_IMAGE。複数キャラのコマは混線を避けるため先頭キャラのみ参照する。
    """
    environ = os.environ if environ is None else environ
    characters = [str(c).strip() for c in (panel.get("characters") or []) if str(c).strip()]
    designs = {}
    for design in (scenario or {}).get("character_designs") or []:
        if isinstance(design, dict) and design.get("name"):
            designs[str(design["name"])] = design
    for name in characters[:1]:
        design = designs.get(name) or {}
        candidates = [
            design.get("reference_image"),
            str(Path(output_dir) / "reference-{}.png".format(name)),
        ]
        for candidate in candidates:
            if candidate and Path(str(candidate)).expanduser().is_file():
                return str(Path(str(candidate)).expanduser())
    fallback = str(environ.get("MANGA_REFERENCE_IMAGE", "") or "").strip()
    if fallback and Path(fallback).expanduser().is_file():
        return str(Path(fallback).expanduser())
    return None


def reference_images_for_panel(panel: dict, scenario: dict, output_dir):
    """コマ登場キャラ全員分の設定画パス（登場順）。見つからないキャラは除く。"""
    characters = [str(c).strip() for c in (panel.get("characters") or []) if str(c).strip()]
    designs = {}
    for design in (scenario or {}).get("character_designs") or []:
        if isinstance(design, dict) and design.get("name"):
            designs[str(design["name"])] = design
    paths = []
    for name in characters:
        design = designs.get(name) or {}
        for candidate in (design.get("reference_image"),
                          str(Path(output_dir) / "reference-{}.png".format(name))):
            if candidate and Path(str(candidate)).expanduser().is_file():
                paths.append(str(Path(str(candidate)).expanduser()))
                break
    return paths


def composite_reference_images(images, tones=None):
    """複数キャラの設定画を横並び1枚に合成する。

    複数キャラコマでIP-Adapterを切ると髪型が揺れる。単一参照を渡すと
    顔タイル化・混線する。全員分を横並びにした参照を弱いscaleで渡すと、
    両方の特徴が埋め込みに入り、構図の引っ張りも抑えられる想定。
    """
    from PIL import Image as PILImage
    tones = list(tones or [])
    crops = [
        emphasize_reference_tone(
            crop_reference_image(img.convert("RGB")),
            tones[index] if index < len(tones) else "")
        for index, img in enumerate(images)
    ]
    if len(crops) == 1:
        return crops[0]
    side = 512
    canvas = PILImage.new("RGB", (side * len(crops), side), "white")
    for index, crop in enumerate(crops):
        canvas.paste(crop.resize((side, side)), (index * side, 0))
    return canvas


def multi_reference_scale(environ, base_scale: float) -> float:
    """複数キャラ参照時のscale。既定は単独の0.6倍（上限0.45）。

    0.35では複数コマの髪明度が両者とも暗側へ寄り、単独コマの
    明るい髪と不一致だったため引き上げた。混線が出たら環境変数で下げる。
    """
    raw = str((environ or {}).get("MANGA_IP_ADAPTER_MULTI_SCALE", "") or "").strip()
    if raw:
        try:
            value = float(raw)
        except ValueError:
            value = -1.0
        if 0.0 <= value <= 1.0:
            return value
    return round(min(0.45, base_scale * 0.6), 4)


def build_reference_prompt(design: dict) -> str:
    """設定画（参照画像）生成用プロンプト。全身・正面・無地背景で固定要素を写す。

    実機の設定画は男女で髪明度が逆転していた（白髪女性→黒髪、
    黒髪男性→白髪女性寄り）。原因は設計文をそのまま長く注入して
    CLIP 77トークンで切れ、性別タグも無かったこと。コマ側と同じ
    圧縮固定ブロック（性別・重み付き髪・服装）を先頭に置き、
    予算内に収める。
    """
    body = str(design.get("design", "") or "").strip()
    must_keep = str(design.get("must_keep", "") or "").strip()
    block_text = ""
    try:
        consistency = _import_sibling("consistency")
        tone = consistency.monochrome_tone_text
        strong = consistency.strong_hair_tone_text
        block = consistency.build_character_block(design)
        block_text = _compact_block(strong(tone(block["prompt_block"])))
        body, must_keep = strong(tone(body)), strong(tone(must_keep))
    except Exception:
        pass
    # 固定ブロックに入らなかった設計要素は予算の範囲で短い句だけ補う。
    extra = []
    seen = block_text.lower()
    for clause in [c.strip(" .") for c in body.split(",") if c.strip()]:
        if clause.lower() in seen or len(clause.split()) > 5:
            continue
        extra.append(clause)
        seen += ", " + clause.lower()
        if len(extra) >= 3:
            break
    parts = [
        "solo, adult, exactly one character",
        block_text or must_keep,
        ", ".join(extra),
        "upper body portrait, waist up, facing viewer, neutral expression, "
        "plain white background, fully clothed, outfit clearly visible, "
        "hairstyle clearly visible, monochrome manga ink style, "
        "clean finished line art, smooth gray tone shading, "
        "character design sheet, no text",
    ]
    prompt = ", ".join(part for part in parts if part)
    # 予算超過時は補足句から落とす（固定ブロックと定型句は残す）。
    while len(prompt.split()) > 52 and extra:
        extra.pop()
        parts[2] = ", ".join(extra)
        prompt = ", ".join(part for part in parts if part)
    return prompt


def reference_negative(design: dict) -> str:
    """設定画用ネガティブ。反対明度の髪と逆性別を名指しで止める。"""
    parts = [REFERENCE_NEGATIVE]
    try:
        consistency = _import_sibling("consistency")
        block = consistency.build_character_block(design)
        opposite = consistency.opposite_hair_negative(block.get("hair_tone"))
        if opposite:
            parts.append(opposite)
        segments = [seg.strip() for seg in block["prompt_block"].split(",")]
        if "1girl" in segments:
            parts.append("1boy, male, man, masculine")
        elif "1boy" in segments:
            parts.append("1girl, female, woman, dress, skirt, pumps, heels")
    except Exception:
        pass
    return ", ".join(parts)


def reference_candidate_count(environ=None) -> int:
    """設定画の候補数。参照が逆転すると全コマが崩れるため複数から選ぶ。"""
    environ = os.environ if environ is None else environ
    try:
        count = int(environ.get("MANGA_REFERENCE_CANDIDATES", "3"))
    except (TypeError, ValueError):
        count = 3
    return max(1, min(6, count))


REFERENCE_NEGATIVE = (
    "sketch, pencil rough, rough lines, unfinished, nude, bare shoulders, "
    "hair covering body, hair texture filling frame, close-up hair, "
    "text, letters, watermark, multiple characters, duplicate"
)


def crop_reference_image(image):
    """参照画像を顔・上半身寄りに切り抜く。

    全身・髪の質感が強い参照はIP-Adapterが構図と質感を引っ張り、
    コマが髪テクスチャで埋まる崩壊を起こした。中央上部の正方形に
    切り抜いて顔と服装の特徴だけを渡す。
    """
    width, height = image.size
    side = min(width, int(height * 0.62))
    left = max(0, (width - side) // 2)
    return image.crop((left, 0, left + side, side))


def emphasize_reference_tone(image, tone):
    """設定画の明度を髪トーン方向へ寄せてIP-Adapter参照に使う。

    設定画自体の髪が中間トーンだと、参照scaleを上げても生成側の
    髪明度が暗側へ流れた。light は影を持ち上げ、dark は沈める
    ガンマ補正で、参照埋め込みの明度信号を強める。
    """
    gamma = {"light": 0.65, "dark": 1.5}.get(str(tone or ""))
    if gamma is None:
        return image
    lut = [min(255, int(255 * ((i / 255.0) ** gamma) + 0.5)) for i in range(256)]
    return image.point(lut * len(image.getbands()))


def reference_tones_for_panel(panel, scenario):
    """コマ登場キャラの髪明度区分を登場順に返す。"""
    try:
        hair_tone_of = _import_sibling("consistency").hair_tone_of
    except Exception:
        return []
    designs = {}
    for design in (scenario or {}).get("character_designs") or []:
        if isinstance(design, dict) and design.get("name"):
            designs[str(design["name"])] = design
    tones = []
    for name in panel.get("characters") or []:
        design = designs.get(str(name)) or {}
        tones.append(hair_tone_of(
            "{} {}".format(design.get("must_keep", ""), design.get("design", ""))))
    return tones


def generate_reference_images(
    work: dict,
    output_dir: Union[str, Path],
    seed: int = 2026,
    *,
    torch_module=None,
    pipeline_class=None,
    environ=None,
) -> dict:
    """character_designsごとに設定画 reference-<名前>.png を生成する。

    IP-Adapter参照の元画像。参照自体はIP-Adapterなしで生成する。
    既存の設定画は上書きする（作り直し用途）。
    """
    if torch_module is None:
        import torch as torch_module
    if pipeline_class is None:
        from diffusers import StableDiffusionXLPipeline as pipeline_class
    environ = os.environ if environ is None else environ
    scenario = (work or {}).get("scenario_json") or {}
    designs = [
        design for design in scenario.get("character_designs") or []
        if isinstance(design, dict) and str(design.get("name", "")).strip()
    ]
    if not designs:
        raise ValueError("character_designsがありません")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    model_path = environ.get(
        "MANGA_IMAGE_MODEL",
        "/Users/an/workspace/ComfyUI/models/checkpoints/illustriousXL_v01.safetensors",
    )
    device, torch_dtype = _device_and_dtype(torch_module)
    pipeline = load_image_pipeline(model_path, torch_dtype, pipeline_class)
    pipeline.to(device)
    enable_vae_tiling(pipeline)
    if device == "cpu":
        pipeline.enable_attention_slicing()
    results = []
    try:
        for index, design in enumerate(designs):
            name = str(design["name"]).strip()
            prompt = build_reference_prompt(design)
            negative = NEGATIVE_PROMPT + ", " + reference_negative(design)
            # 設定画が髪明度・性別で逆転すると IP-Adapter が全コマへ
            # 逆転を伝播する（実機で確認）。候補を複数生成し、髪明度と
            # 幾何監査で採点して最良だけを参照に採用する。
            best = None
            records = []
            for cand in range(reference_candidate_count(environ)):
                cand_seed = int(seed) + index * 101 + cand * 100003
                generator = torch_module.Generator(device=device).manual_seed(cand_seed)
                image = pipeline(
                    prompt=prompt,
                    negative_prompt=negative,
                    width=832,
                    height=1024,
                    num_inference_steps=35,
                    guidance_scale=7.0,
                    generator=generator,
                ).images[0]
                if color_mode(environ) == "monochrome":
                    image = apply_monochrome_finish(image)
                scored = score_candidate_image(
                    image, expected_count=1, composition="medium_shot",
                    prompt=prompt)
                records.append({"seed": cand_seed, "score": scored["score"],
                                "warnings": scored["warnings"],
                                "hair_luminance": scored.get("hair_luminance", [])})
                if best is None or scored["score"] > best[0]["score"]:
                    best = (scored, image)
                if scored["score"] >= 95:
                    break
            path = output_dir / "reference-{}.png".format(name)
            best[1].save(path)
            results.append({"name": name, "reference_image": str(path),
                            "score": best[0]["score"], "candidates": records})
    finally:
        del pipeline
    return {"references": results}


def enable_vae_tiling(pipeline):
    """VAEデコードのメモリを抑える（1.5倍解像度でMPS OOM実機発生）。"""
    for method in ("enable_vae_tiling", "enable_vae_slicing"):
        fn = getattr(pipeline, method, None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass
    return pipeline


def _device_and_dtype(torch_module):
    if getattr(torch_module, "cuda", None) and torch_module.cuda.is_available():
        return "cuda", torch_module.float16
    mps = getattr(getattr(torch_module, "backends", None), "mps", None)
    if mps and mps.is_available():
        dtype = getattr(torch_module, "float16", torch_module.bfloat16)
        return "mps", dtype
    return "cpu", torch_module.float32


def generate_panel_images(
    work: dict,
    output_dir: Union[str, Path],
    seed: int = 2026,
    panel_no: Optional[Union[int, List[int]]] = None,
    *,
    torch_module=None,
    pipeline_class=None,
    img2img_class=None,
    translator=None,
    environ=None,
    stage: str = "final",
) -> dict:
    """Translate, generate selected panels, save PNGs, and return CLI result JSON."""
    if torch_module is None:
        import torch as torch_module
    if pipeline_class is None:
        from diffusers import StableDiffusionXLPipeline as pipeline_class
    if translator is None:
        translator = translate_work_for_images
    environ = os.environ if environ is None else environ
    if stage not in STAGE_CONFIG:
        raise ValueError("画像生成段階はrough/draft/line/finalにしてください")

    translated_work = translator(work)
    scenario = translated_work["scenario_json"]
    all_panels = [panel for page in scenario["pages"] for panel in page.get("panels", [])]
    panels = select_panels(all_panels, panel_no)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    model_path = environ.get(
        "MANGA_IMAGE_MODEL",
        "/Users/an/workspace/ComfyUI/models/checkpoints/illustriousXL_v01.safetensors",
    )
    lora_path = environ.get("MANGA_LORA_PATH", "")
    lora_weight = environ.get("MANGA_LORA_WEIGHT", "0")
    lora_paths = parse_lora_paths(environ)
    device, torch_dtype = _device_and_dtype(torch_module)
    ip_config = ip_adapter_config(environ)
    image_encoder = None
    if ip_config is not None:
        from transformers import CLIPVisionModelWithProjection
        image_encoder = CLIPVisionModelWithProjection.from_pretrained(
            ip_config["encoder_path"], torch_dtype=torch_dtype)
    pipeline = None
    results = []
    try:
        pipeline = load_image_pipeline(
            model_path, torch_dtype, pipeline_class, lora_path, lora_weight,
            image_encoder=image_encoder, lora_paths=lora_paths,
        )
        pipeline.to(device)
        enable_vae_tiling(pipeline)
        if device == "cpu":
            pipeline.enable_attention_slicing()
        if ip_config is not None:
            attach_ip_adapter(pipeline, ip_config, torch_dtype)
            pipeline.to(device)

        try:
            bible = _import_sibling("consistency").build_story_bible(scenario)
        except Exception:
            bible = None
        aspects = frame_aspects_for_pages(scenario.get("pages", []))
        for panel_number, panel in panels:
            # キャラ別LoRAはコマの登場キャラで切り替える（単独は強く、
            # 複数は弱めて混線を抑える。風景コマは0）。
            apply_panel_lora(
                pipeline, panel,
                getattr(pipeline, "_manga_lora_weight", 0.0))
            mode = color_mode(environ)
            prompt = build_panel_prompt(panel, stage, bible=bible, mode=mode)
            negative_extra = ""
            if bible:
                try:
                    negative_extra = ", ".join(
                        _import_sibling("consistency").panel_prompt_blocks(panel, bible)["negative_blocks"])
                except Exception:
                    negative_extra = ""
            frame_width, frame_height = aspects.get(panel_number, (0, 0))
            image_width, image_height = panel_image_size(frame_width, frame_height)
            scale = STAGE_CONFIG[stage]["size_scale"]
            # 候補生成は等倍（SDXLネイティブ）で行う。1.5倍直接生成は
            # 構図が崩れたため、拡大は採用候補へのhires img2imgで行う
            # （hires_config参照。旧MANGA_IMAGE_SIZE_SCALEはhires倍率）。
            if scale != 1.0:
                image_width = max(64, int(image_width * scale) // 8 * 8)
                image_height = max(64, int(image_height * scale) // 8 * 8)
            panel_seed = int(seed) + panel_number - 1
            generator = torch_module.Generator(device=device).manual_seed(panel_seed)
            negative = ((ROUGH_NEGATIVE_PROMPT if stage in {"rough", "draft"} else NEGATIVE_PROMPT)
                        + (", " + negative_extra if negative_extra else ""))
            comp_negative = composition_negative(panel)
            if comp_negative:
                negative += ", " + comp_negative
            if mode == "monochrome" and MONOCHROME_NEGATIVE not in negative:
                negative += ", " + MONOCHROME_NEGATIVE
            prev_image = previous_stage_image(output_dir, panel_number, stage, environ)
            reference_path = None
            reference_kwargs = {}
            # 単独キャラは設定画を通常scaleで参照する。複数キャラは全員分の
            # 設定画を横並び合成し、弱いscaleで渡す（単一参照は顔タイル化・
            # 混線、無効化は髪型の揺れが主因だった）。全員分の参照が揃わない
            # 場合は混線を避けて無効化する。接続済みパイプラインは毎回
            # image_embedsが必須なので、無効時は白画像＋scale 0。
            if ip_config is not None:
                from PIL import Image as PILImage
                char_count = len(panel.get("characters") or [])
                reference_paths = reference_images_for_panel(
                    panel, scenario, output_dir)
                if char_count <= 1:
                    reference_path = reference_image_for_panel(
                        panel, scenario, output_dir, environ)
                    if reference_path:
                        tones = reference_tones_for_panel(panel, scenario)
                        reference_kwargs["ip_adapter_image"] = emphasize_reference_tone(
                            crop_reference_image(
                                PILImage.open(reference_path).convert("RGB")),
                            tones[0] if tones else "")
                        scale = ip_config["scale"]
                    else:
                        reference_kwargs["ip_adapter_image"] = PILImage.new(
                            "RGB", (512, 512), "white")
                        scale = 0.0
                elif len(reference_paths) >= char_count:
                    reference_kwargs["ip_adapter_image"] = composite_reference_images(
                        [PILImage.open(p) for p in reference_paths],
                        tones=reference_tones_for_panel(panel, scenario))
                    scale = multi_reference_scale(environ, ip_config["scale"])
                    reference_path = "+".join(reference_paths)
                else:
                    reference_kwargs["ip_adapter_image"] = PILImage.new(
                        "RGB", (512, 512), "white")
                    scale = 0.0
                    reference_path = None
                if hasattr(pipeline, "set_ip_adapter_scale"):
                    pipeline.set_ip_adapter_scale(scale)
            # 候補選択: seedをずらして複数候補を生成し、幾何監査と
            # 顔数一致で最も崩れの少ないものを採用する（速度より完成度）。
            # MANGA_CANDIDATES=1 のときは従来通り1枚だけ生成する。
            total_candidates = candidate_count(environ)
            # 候補3枚とも髪明度が外れるコマがあったため、最良候補が
            # 90点未満なら最大6枚まで追加生成する（速度より完成度）。
            candidate_limit = total_candidates
            expected_count = len(panel.get("characters") or [])
            composition = panel.get("composition", "")
            best = None
            candidate_records = []
            cand_index = 0
            while cand_index < candidate_limit:
                cand_seed = panel_seed + cand_index * 100003
                generator = torch_module.Generator(device=device).manual_seed(cand_seed)
                used_img2img = False
                output = None
                if prev_image is not None:
                    # 前段階の絵を下敷きに線を足す（漫画の工程再現）。
                    try:
                        if img2img_class is None:
                            from diffusers import StableDiffusionXLImg2ImgPipeline as img2img_class
                        from PIL import Image as PILImage
                        base = PILImage.open(prev_image).convert("RGB").resize(
                            (image_width, image_height))
                        img2img = img2img_class(**pipeline.components)
                        output = img2img(
                            prompt=prompt,
                            negative_prompt=negative,
                            image=base,
                            strength=STAGE_CONFIG[stage]["strength"],
                            num_inference_steps=min(60, int(STAGE_CONFIG[stage]["steps"] / STAGE_CONFIG[stage]["strength"])),
                            guidance_scale=guidance_scale(environ),
                            generator=generator,
                            **reference_kwargs,
                        )
                        used_img2img = True
                    except Exception:
                        used_img2img = False
                if not used_img2img:
                    output = pipeline(
                        prompt=prompt,
                        negative_prompt=negative,
                        height=image_height,
                        width=image_width,
                        num_inference_steps=STAGE_CONFIG[stage]["steps"],
                        guidance_scale=guidance_scale(environ),
                        generator=generator,
                        **reference_kwargs,
                    )
                raw_image = output.images[0]
                finished = raw_image
                if mode == "monochrome":
                    finished = apply_monochrome_finish(finished)
                if total_candidates > 1:
                    cand_path = output_dir / "panel-{}-cand{}.png".format(
                        panel_number, cand_index + 1)
                    finished.save(cand_path)
                    scored = score_candidate_image(
                        finished, expected_count, composition, prompt=prompt)
                else:
                    cand_path = None
                    scored = {"score": None, "face_count": None, "warnings": []}
                candidate_records.append({
                    "index": cand_index + 1,
                    "seed": cand_seed,
                    "score": scored["score"],
                    "face_count": scored["face_count"],
                    "warnings": scored["warnings"],
                    "image_path": str(cand_path) if cand_path else None,
                })
                if best is None or (scored["score"] or 0) > (best[0]["score"] or 0):
                    best = (scored, finished, cand_seed, used_img2img, raw_image)
                # 満点候補が出たら残りは生成しない（無駄な時間を避ける）。
                if scored["score"] is not None and scored["score"] >= 100:
                    break
                try:
                    if device == "mps":
                        torch_module.mps.empty_cache()
                except Exception:
                    pass
                cand_index += 1
                if (cand_index >= candidate_limit and total_candidates >= 2
                        and candidate_limit < 6
                        and best is not None and (best[0]["score"] or 0) < 90):
                    candidate_limit = 6
            scored, finished, chosen_seed, used_img2img, raw_image = best
            # hires方式＋顔描き直し（final段階のみ）。等倍で確定した
            # 構図を保ったまま、採用候補だけを低denoise img2imgで
            # 1.5倍へ拡大し、顔切り抜きを768pxで描き直して戻す。
            # 採点が大きく下がったら差し戻す（構図崩れの保険）。
            refine_info = {"hires": False, "hires_scale": 1.0,
                           "face_detail": 0, "refined_score": scored["score"],
                           "hires_error": "", "face_detail_error": "", "face_detail_plan": 0}
            if stage == "final":
                from PIL import Image as PILImage
                hires = hires_config(environ)
                detail_cfg = face_detail_config(environ)
                img2img_pipeline = None
                # MPSではIP-Adapter併用img2imgがview/reshapeエラーになる
                # （実機、scale0でも再発）。refine段だけIPを外し、
                # 次コマのtxt2img前に再attachする。構図は等倍で確定済み。
                refine_reference_kwargs = reference_kwargs
                ip_unloaded = False
                if ip_config is not None and hasattr(
                        pipeline, "unload_ip_adapter"):
                    try:
                        pipeline.unload_ip_adapter()
                        refine_reference_kwargs = {}
                        ip_unloaded = True
                    except Exception:
                        refine_reference_kwargs = reference_kwargs

                def _img2img_pipeline():
                    nonlocal img2img_pipeline, img2img_class
                    if img2img_pipeline is None:
                        if img2img_class is None:
                            from diffusers import (
                                StableDiffusionXLImg2ImgPipeline as img2img_class)
                        img2img_pipeline = img2img_class(**pipeline.components)
                        # VAEタイリング有効だとMPS img2imgが
                        # view/reshapeエラーになる（実機単体検証:
                        # タイリングなし1536x960は成功）。components共有で
                        # txt2img側のタイリング状態を引き継ぐため明示的に切る。
                        for _disable in ("disable_tiling", "disable_slicing"):
                            try:
                                getattr(img2img_pipeline.vae, _disable)()
                            except Exception:
                                pass
                    return img2img_pipeline

                def _finish(image):
                    if mode == "monochrome":
                        return apply_monochrome_finish(image)
                    return image

                def _rescore(image):
                    return score_candidate_image(
                        image, expected_count, composition, prompt=prompt)


                def _run_refine_img2img(prompt_text, image, strength, steps, seed):
                    """hires/顔描き直しのimg2img。MPSでIP-Adapter併用時に
                    view/reshapeエラーが出た（実機）ため、失敗したら
                    IP scale0＋白画像で1回だけ再試行する。構図は等倍
                    生成で確定済みなので、拡大段で参照は必須ではない。
                    """
                    generator = torch_module.Generator(
                        device=device).manual_seed(seed)
                    try:
                        return _img2img_pipeline()(
                            prompt=prompt_text, negative_prompt=negative,
                            image=image, strength=strength,
                            num_inference_steps=steps,
                            guidance_scale=guidance_scale(environ),
                            generator=generator, **refine_reference_kwargs)
                    except Exception:
                        if not refine_reference_kwargs:
                            raise
                        try:
                            if device == "mps":
                                torch_module.mps.empty_cache()
                        except Exception:
                            pass
                        pipe = _img2img_pipeline()
                        if hasattr(pipe, "set_ip_adapter_scale"):
                            pipe.set_ip_adapter_scale(0.0)
                        generator = torch_module.Generator(
                            device=device).manual_seed(seed)
                        return pipe(
                            prompt=prompt_text, negative_prompt=negative,
                            image=image, strength=strength,
                            num_inference_steps=steps,
                            guidance_scale=guidance_scale(environ),
                            generator=generator,
                            ip_adapter_image=PILImage.new(
                                "RGB", (512, 512), "white"))

                before = scored if scored["score"] is not None else _rescore(finished)
                if hires["enabled"] and hires["scale"] > 1.0:
                    target = hires_target_size(
                        finished.width, finished.height, hires["scale"])
                    try:
                        base = raw_image.convert("RGB").resize(
                            target, PILImage.Resampling.LANCZOS)
                        output = _run_refine_img2img(
                            prompt, base, hires["denoise"], hires["steps"],
                            chosen_seed + 777)
                        refined = _finish(output.images[0])
                        after = _rescore(refined)
                        if should_accept_refined(before["score"], after["score"]):
                            finished = refined
                            before = after
                            refine_info["hires"] = True
                        else:
                            # 崩れたら構図そのままの単純拡大に差し戻す。
                            finished = finished.resize(
                                target, PILImage.Resampling.LANCZOS)
                        refine_info["hires_scale"] = hires["scale"]
                    except Exception as error:
                        # 握り潰すと実機でhiresが効かない理由が追えない。
                        refine_info["hires_error"] = str(error)[-500:]
                if detail_cfg["enabled"] and expected_count > 0:
                    try:
                        lettering = _import_sibling("lettering")
                        boxes = lettering.detect_face_boxes(
                            finished.convert("RGB"))
                        plan = face_detail_plan(
                            pixel_face_boxes(
                                boxes, finished.width, finished.height),
                            finished.width, finished.height)
                        refine_info["face_detail_plan"] = len(plan)
                        detailed = finished
                        done = 0
                        for index, item in enumerate(plan[:expected_count]):
                            crop_box = item["crop"]
                            crop = detailed.convert("RGB").crop(crop_box).resize(
                                (detail_cfg["size"], detail_cfg["size"]),
                                PILImage.Resampling.LANCZOS)
                            output = _run_refine_img2img(
                                ("monochrome manga, detailed face, "
                                 "sharp eyes, clean ink line art, "
                                 "smooth gray tones"
                                 if mode == "monochrome" else
                                 "detailed face, sharp eyes, clean line art"),
                                crop, detail_cfg["denoise"],
                                detail_cfg["steps"],
                                chosen_seed + 888 + index)
                            patch = _finish(output.images[0])
                            detailed = paste_face_detail(
                                detailed, patch, crop_box)
                            done += 1
                        if done:
                            after = _rescore(detailed)
                            if should_accept_refined(
                                    before["score"], after["score"]):
                                finished = detailed
                                before = after
                                refine_info["face_detail"] = done
                    except Exception as error:
                        refine_info["face_detail_error"] = str(error)[-500:]
                refine_info["refined_score"] = before["score"]
                if ip_unloaded:
                    try:
                        # unloadでimage_encoderも外れる。再attach前に戻す
                        # （戻さないと次コマでNoneTypeエラー、実機）。
                        if getattr(pipeline, "image_encoder", None) is None:
                            pipeline.image_encoder = image_encoder
                        attach_ip_adapter(pipeline, ip_config, torch_dtype)
                        pipeline.to(device)
                    except Exception as error:
                        refine_info["hires_error"] = (
                            refine_info.get("hires_error", "")
                            + " reattach: " + str(error)[-300:])
                try:
                    if device == "mps":
                        torch_module.mps.empty_cache()
                except Exception:
                    pass
            suffix = STAGE_CONFIG[stage]["suffix"]
            image_path = output_dir / "panel-{}{}.png".format(panel_number, suffix)
            finished.save(image_path)
            results.append({
                "panel_no": panel_number,
                "prompt": prompt,
                "seed": chosen_seed,
                "image_path": str(image_path),
                "width": finished.width,
                "height": finished.height,
                "base_width": image_width,
                "base_height": image_height,
                "img2img": used_img2img,
                "hires": refine_info["hires"],
                "hires_scale": refine_info["hires_scale"],
                "face_detail": refine_info["face_detail"],
                "hires_error": refine_info.get("hires_error", ""),
                "face_detail_error": refine_info.get("face_detail_error", ""),
                "face_detail_plan": refine_info.get("face_detail_plan", 0),
                "refined_score": refine_info["refined_score"],
                "reference_image": reference_path,
                "candidates": candidate_records,
                "candidate_score": scored["score"],
            })
        # 目視評価と原因切り分けのため、実際に使ったプロンプトを保存する。
        try:
            (output_dir / "prompts.json").write_text(
                json.dumps(results, ensure_ascii=False, indent=2),
                encoding="utf-8")
        except Exception:
            pass
        return {
            "panels": results,
            "character_designs": scenario.get("character_designs", []),
            "stage": stage,
        }
    finally:
        import gc
        output = None
        generator = None
        pipeline = None
        gc.collect()
        if device == "mps":
            mps_backend = getattr(torch_module, "mps", None)
            if mps_backend and hasattr(mps_backend, "empty_cache"):
                mps_backend.empty_cache()


if __name__ == "__main__":
    generate_images_cli()
