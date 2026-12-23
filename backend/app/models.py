from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class CharacterAttributes(BaseModel):
    role: Literal["protagonist", "other"]
    age_group: str = ""
    hairstyle: str = ""
    clothing: str = ""
    personality: str = ""


class ScenarioInput(BaseModel):
    genre: str
    mood: str = ""
    format: str = "1-page"
    ending: str = ""
    characters: List[CharacterAttributes] = Field(default_factory=list)
    synopsis: str


class Dialogue(BaseModel):
    speaker: str = ""
    text: str = ""
    bubble: Literal["normal", "shout", "thought", "whisper"] = "normal"


class Panel(BaseModel):
    size: Literal["large", "medium", "small"] = "medium"
    scene: str = ""
    characters: List[str] = Field(default_factory=list)
    action: str = ""
    expression: str = ""
    composition: str = ""
    dialogue: List[Dialogue] = Field(default_factory=list)
    sfx: str = ""


class Page(BaseModel):
    panels: List[Panel]


class Scenario(BaseModel):
    title: str
    pages: List[Page]


class WorkUpdate(BaseModel):
    scenario: Scenario


class LayoutRequest(BaseModel):
    template_id: str = ""
    page_no: int = 1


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
