from typing import List, Literal, Optional

from pydantic import BaseModel, Field, validator


class CharacterAttributes(BaseModel):
    role: Literal["protagonist", "other"]
    name: str = ""
    role_label: str = ""
    age_group: str = ""
    hairstyle: str = ""
    clothing: str = ""
    personality: str = ""
    visual_design: str = ""


class CharacterConceptRequest(BaseModel):
    genre: str
    mood: str = ""
    ending: str = ""
    page_count: int = Field(default=1, ge=1, le=24)
    synopsis: str
    previous_characters: List[CharacterAttributes] = Field(default_factory=list)


class ScenarioInput(BaseModel):
    genre: str
    mood: str = ""
    format: str = "1-page"
    page_count: int = Field(default=1, ge=1, le=24)
    ending: str = ""
    characters: List[CharacterAttributes] = Field(default_factory=list)
    synopsis: str


class Dialogue(BaseModel):
    speaker: str = ""
    text: str = ""
    bubble: Literal["normal", "shout", "thought", "whisper", "monologue"] = "normal"
    # 吹き出し中心のコマ内比率（0〜1）。Noneなら自動配置。
    x: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    y: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class CharacterDesign(BaseModel):
    name: str
    name_en: str = ""
    design: str
    must_keep: str = ""
    must_avoid: str = ""
    reference_image: str = ""
    # 設定画生成用にキャラ案から補完した仮設計。英訳で正式設計に置き換える。
    provisional: bool = False


class Panel(BaseModel):
    size: Literal["normal", "large", "medium", "small"] = "normal"
    scene: str = ""
    characters: List[str] = Field(default_factory=list)
    action: str = ""
    expression: str = ""
    composition: Literal[
        "wide_shot",
        "medium_shot",
        "close_up_eyes",
        "low_angle",
        "high_angle",
        "action_blur",
        "over_shoulder",
        "dutch_angle",
        "detail",
    ] = "medium_shot"
    effect: Literal["none", "breakout", "bleed"] = "none"
    # 場面転換の記号: none=通常, scene_change=場所が変わる, time_skip=時間経過,
    # flashback=回想。転換コマは引き・空コマで読者に切り替わりを伝える。
    transition: Literal["none", "scene_change", "time_skip", "flashback"] = "none"
    # 場面タグ: 導入/日常/接近/緊張/山場/余韻/転換/間。カメラ・サイズの推奨に対応付く
    scene_tag: Literal["", "introduction", "daily", "approach", "tension",
                       "climax", "afterglow", "transition", "silent_beat"] = ""
    draft_dialogue: List[Dialogue] = Field(default_factory=list)
    dialogue: List[Dialogue] = Field(default_factory=list)
    dialogue_manual: bool = False
    sfx: str = ""
    # オノマトペ中心のコマ内比率（0〜1）。Noneなら自動配置。
    sfx_x: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    sfx_y: Optional[float] = Field(default=None, ge=0.0, le=1.0)

    @validator("composition", pre=True)
    def normalize_legacy_composition(cls, value):
        supported = {
            "wide_shot",
            "medium_shot",
            "close_up_eyes",
            "low_angle",
            "high_angle",
            "action_blur",
            "over_shoulder",
            "dutch_angle",
            "detail",
        }
        if isinstance(value, str) and value in supported:
            return value
        text = str(value or "").lower()
        if any(word in text for word in ("wide", "全景", "遠景")):
            return "wide_shot"
        if any(word in text for word in ("close", "顔", "目", "アップ")):
            return "close_up_eyes"
        if any(word in text for word in ("low", "見上", "煽り")):
            return "low_angle"
        if any(word in text for word in ("high", "俯瞰", "見下")):
            return "high_angle"
        if any(word in text for word in ("action", "blur", "動き", "迫力")):
            return "action_blur"
        if any(word in text for word in ("肩越し", "over")):
            return "over_shoulder"
        if any(word in text for word in ("傾", "斜め")):
            return "dutch_angle"
        if any(word in text for word in ("detail", "部分")):
            return "detail"
        return "medium_shot"


class Page(BaseModel):
    panels: List[Panel] = Field(min_items=1, max_items=7)
    # 選択済みレイアウト案（A標準/Bセリフ優先/C見せ場優先）。空は推奨案。
    layout_proposal: str = ""


class Scenario(BaseModel):
    title: str
    pages: List[Page] = Field(min_items=1, max_items=24)
    story_text: str = ""
    character_designs: List[CharacterDesign] = Field(default_factory=list)


class WorkUpdate(BaseModel):
    scenario: Scenario


class LayoutRequest(BaseModel):
    template_id: str = ""
    page_no: int = 1
    proposal: str = ""


class DialogueRewriteRequest(BaseModel):
    panel_no: Optional[int] = None
    page_no: int = Field(default=1, ge=1, le=24)


class EvaluationRequest(BaseModel):
    thresholds: dict = Field(
        default_factory=lambda: {
            "顔の一貫性": 70,
            "手・体の崩れ": 70,
            "吹き出しの被り": 80,
            "読み順": 90,
            "話のつながり": 60,
        }
    )
    max_attempts: int = 3
    page_no: int = Field(default=1, ge=1, le=24)


class SettingsConfig(BaseModel):
    ollama_url: str = "http://127.0.0.1:11434"
    llm_model: str = "qwen3:14b"
    vlm_model: str = "qwen2.5vl:7b"
    image_model: str = "/Users/an/workspace/ComfyUI/models/checkpoints/illustriousXL_v01.safetensors"
    color_mode: Literal["monochrome", "color"] = "monochrome"
    face_model: str = "/Users/an/workspace/models/yolov8x6_animeface.pt"
    face_confidence: float = Field(default=0.50, ge=0.0, le=1.0)
    max_attempts: int = Field(default=3, ge=1, le=10)
    thresholds: dict = Field(
        default_factory=lambda: {
            "顔の一貫性": 70,
            "手・体の崩れ": 70,
            "吹き出しの被り": 80,
            "読み順": 90,
            "話のつながり": 60,
        }
    )


class LetteringPanelUpdate(BaseModel):
    panel_index: int = Field(ge=0)
    dialogue: List[Dialogue] = Field(default_factory=list)
    sfx: str = ""
    sfx_x: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    sfx_y: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class LetteringUpdate(BaseModel):
    """漫画編集画面からの吹き出し・オノマトペ編集の保存と再レタリング。"""

    page_no: int = Field(default=1, ge=1, le=24)
    template_id: str = ""
    panels: List[LetteringPanelUpdate] = Field(default_factory=list)


class FaceRectInput(BaseModel):
    x0: int = Field(ge=0)
    y0: int = Field(ge=0)
    x1: int = Field(ge=0)
    y1: int = Field(ge=0)
    source: str = "manual"


class FaceSwapDetectRequest(BaseModel):
    """顔変更（追加機能）の顔検出。土台ページかアップロード画像。"""
    page_no: int = Field(default=1, ge=1, le=24)
    source_image_base64: str = ""


class FaceSwapFacesUpdate(BaseModel):
    """顔矩形の手動修正の保存。"""
    page_no: int = Field(default=1, ge=1, le=24)
    faces: List[FaceRectInput] = Field(default_factory=list)


class FaceSwapRequest(BaseModel):
    """顔変更（追加機能）: 髪色・目の色の指定、または参照イラスト抽出。"""
    page_no: int = Field(default=1, ge=1, le=24)
    preset: str = ""
    hair_color: str = ""
    eye_color: str = ""
    hair_strength: float = Field(default=1.0, ge=0.0, le=1.0)
    eye_strength: float = Field(default=1.0, ge=0.0, le=1.0)
    faces: List[FaceRectInput] = Field(default_factory=list)
    source_image_base64: str = ""
    reference_image_base64: str = ""
