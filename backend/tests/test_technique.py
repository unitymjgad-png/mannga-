"""漫画技法の組み込み（吹き出し読み順・演出チェック・生成指示）のテスト。"""

from backend.app.lettering import choose_dialogue_position
from backend.app.quality import check_scenario_quality
from backend.app.scenario import build_generation_prompt


def test_first_dialogue_goes_top_right_and_last_bottom_left():
    frame = (0, 0, 600, 600)
    first = choose_dialogue_position(
        frame, 180, 100, [], reading_index=0, reading_count=2
    )
    last = choose_dialogue_position(
        frame, 180, 100, [], reading_index=1, reading_count=2
    )
    # 右上から左下へ読む順に配置される
    assert first[0] > last[0]
    assert first[1] < last[1]


def test_middle_dialogue_sits_between_first_and_last():
    frame = (0, 0, 600, 600)
    positions = [
        choose_dialogue_position(
            frame, 160, 90, [], reading_index=index, reading_count=3
        )
        for index in range(3)
    ]
    xs = [position[0] for position in positions]
    ys = [position[1] for position in positions]
    assert xs[0] >= xs[1] >= xs[2]
    assert ys[0] <= ys[1] <= ys[2]


def test_face_avoidance_still_beats_reading_order():
    # 顔が右上にあるとき、最初のセリフでも顔を避ける
    frame = (0, 0, 400, 400)
    position = choose_dialogue_position(
        frame,
        180,
        100,
        [(200, 20, 380, 150)],
        reading_index=0,
        reading_count=2,
    )
    # 顔（膨張込み）に重ならない位置が選ばれる
    assert not (position[0] < 380 and position[0] + 180 > 200
                and position[1] < 150 and position[1] + 100 > 20)


def _panel(**overrides):
    panel = {
        "scene": "公園",
        "action": "猫を見つける",
        "expression": "驚き",
        "characters": ["主人公"],
        "composition": "wide_shot",
        "size": "normal",
        "effect": "none",
        "draft_dialogue": [{"speaker": "主人公", "text": "あ、猫だ", "bubble": "normal"}],
        "dialogue": [],
        "sfx": "",
    }
    panel.update(overrides)
    return panel


def _codes(panels):
    scenario = {
        "title": "テスト",
        "pages": [{"panels": panels}],
        "character_designs": [{"name": "主人公"}],
    }
    return [w["code"] for w in check_scenario_quality(scenario)]


def test_same_composition_adjacent_warns():
    panels = [
        _panel(composition="wide_shot"),
        _panel(composition="wide_shot"),
        _panel(composition="medium_shot"),
        _panel(composition="low_angle"),
    ]
    assert "same_composition_adjacent" in _codes(panels)


def test_close_up_streak_and_weak_establishing_warn():
    panels = [
        _panel(composition="close_up_eyes"),
        _panel(composition="detail"),
        _panel(composition="close_up_eyes"),
        _panel(composition="wide_shot"),
    ]
    codes = _codes(panels)
    assert "close_up_streak" in codes
    assert "weak_establishing" in codes


def test_no_showcase_panel_warns_and_showcase_clears_it():
    compositions = ["wide_shot", "medium_shot", "low_angle", "over_shoulder", "medium_shot"]
    panels = [_panel(composition=c) for c in compositions]
    assert "no_showcase_panel" in _codes(panels)
    panels[-1] = _panel(composition="medium_shot", size="large")
    assert "no_showcase_panel" not in _codes(panels)


def test_no_silent_beat_warns_when_every_panel_is_dense():
    dense = [
        {"speaker": "主人公", "text": "セリフ{}".format(i), "bubble": "normal"}
        for i in range(2)
    ]
    compositions = ["wide_shot", "medium_shot", "low_angle", "over_shoulder", "medium_shot"]
    panels = [
        _panel(
            composition=c,
            size="large" if i == 4 else "normal",
            draft_dialogue=[
                {"speaker": "主人公", "text": "言葉{}-{}".format(i, j), "bubble": "normal"}
                for j in range(2)
            ],
        )
        for i, c in enumerate(compositions)
    ]
    assert dense  # 密度の前提確認用
    assert "no_silent_beat" in _codes(panels)


def test_generation_prompt_includes_technique_rules():
    prompt = build_generation_prompt("入力", page_count=2)
    assert "wide_shotで場所と状況" in prompt
    assert "台詞のないコマ（間）" in prompt
    assert "次ページへの引き" in prompt
    assert "右上から左下" in prompt
