import numpy as np
import pytest

from neatauto import runner, vision
from neatauto.vision import THRESH, Templates, find


@pytest.fixture(scope="module")
def tpl():
    return Templates()


def _canvas(seed=0, h=900, w=1600):
    rng = np.random.default_rng(seed)
    img = np.full((h, w), 38, np.uint8)
    img += rng.integers(0, 4, (h, w), dtype=np.uint8)          # 미세한 노이즈
    for x in range(0, w, 60):                                   # 노드 에디터 격자선
        img[:, x] = 46
    for y in range(0, h, 60):
        img[y, :] = 46
    return img


@pytest.mark.parametrize("name", ["nr", "prep", "auto", "cancel", "smallarea"])
def test_templates_load(tpl, name):
    t = tpl.raw(name)
    assert t.ndim == 2 and t.shape[0] >= 10 and t.shape[1] >= 20


@pytest.mark.parametrize("name", ["nr", "prep", "smallarea"])
def test_find_on_grid_background(tpl, name):
    img = _canvas(1)
    t = tpl.raw(name)
    y, x = 301, 717
    img[y:y + t.shape[0], x:x + t.shape[1]] = t
    if name == "nr":
        img[y + t.shape[0] // 2, x - 20:x + t.shape[1] + 20] = 46  # 격자선이 라벨을 가로지름
    b = find(img, t, THRESH[name], (100, 200))
    assert b is not None
    assert abs(b.x - (x + 100)) <= 1 and abs(b.y - (y + 200)) <= 1


def test_not_found_on_empty(tpl):
    assert find(_canvas(2), tpl.raw("nr"), THRESH["nr"]) is None


def test_scaled_template_for_other_dpi(tpl):
    t150 = tpl.get("prep", 144)                                  # 150% 배율
    assert abs(t150.shape[1] - round(tpl.raw("prep").shape[1] * 0.75)) <= 1
    img = _canvas(3)
    img[400:400 + t150.shape[0], 500:500 + t150.shape[1]] = t150
    assert find(img, t150, THRESH["prep"]) is not None


def test_neat_offsets_match_measured_layout():
    # 실제 화면에서 잰 Neat 창(보이는 테두리)과 버튼 가운데
    x, y, w, h = 1071, 209, 1749, 1735
    cancel = (x + w - runner.NEAT_CANCEL[0], y + h - runner.NEAT_CANCEL[1])
    apply_ = (x + w - runner.NEAT_APPLY[0], y + h - runner.NEAT_APPLY[1])
    assert abs(cancel[0] - 2543) <= 3 and abs(cancel[1] - 1911) <= 3
    assert apply_[0] - cancel[0] == runner.APPLY_FROM_CANCEL


def test_max_bright():
    assert vision.max_bright(np.array([[3, 250], [10, 20]], np.uint8)) == 250
    assert vision.max_bright(None) == 0


def test_win_import_safe():
    from neatauto import win
    assert hasattr(win, "click")


def test_node01_requires_node_bar(tpl):
    from neatauto.vision import node01
    t = tpl.raw("n01")
    img = _canvas(4)
    # 노드가 아닌 곳의 '01' 글자 (위에 바 없음)
    img[600:600 + t.shape[0], 300:300 + t.shape[1]] = t
    assert node01(img, t) is None
    # 노드: 숫자 위 7px 에 밝은 바, 9px 에 어두운 줄
    y, x = 300, 900
    img[y:y + t.shape[0], x:x + t.shape[1]] = t
    img[y - 7, x - 10:x + 40] = 162
    img[y - 9, x - 10:x + 40] = 9
    b = node01(img, t)
    assert b is not None and (b.x, b.y) == (x, y)
