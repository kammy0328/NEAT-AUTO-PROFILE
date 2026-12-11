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


def _node_canvas():
    """노드 3개: 소스에 연결된 건 가운데 노드 (가장 왼쪽 · 01 이 아님)."""
    import cv2
    canvas = np.full((1200, 2600, 3), 38, np.uint8)

    def node(x, y):
        cv2.rectangle(canvas, (x + 14, y), (x + 150, y + 120), (55, 55, 55), -1)          # 노드 몸통
        tri = np.array([[x, y + 46], [x, y + 56], [x + 9, y + 51]], np.int32)             # 초록 입력 삼각형
        cv2.fillPoly(canvas, [tri], (30, 200, 140))
        tri2 = tri + [0, 43]
        cv2.fillPoly(canvas, [tri2], (240, 170, 40))                                      # 파란 키 입력
        cv2.rectangle(canvas, (x + 152, y + 46), (x + 161, y + 55), (30, 200, 140), -1)    # 초록 출력 사각형
        return (x - 1, y + 51), (x + 162, y + 51)

    a_in, a_out = node(900, 200)
    b_in, b_out = node(300, 150)
    c_in, c_out = node(1500, 600)
    src = (100, 900)
    cv2.circle(canvas, src, 5, (40, 200, 120), -1)
    cv2.line(canvas, (src[0] + 8, src[1]), a_in, (150, 150, 150), 2, cv2.LINE_AA)
    cv2.line(canvas, a_out, b_in, (150, 150, 150), 2, cv2.LINE_AA)       # A → B (뒤로 감)
    cv2.line(canvas, b_out, c_in, (150, 150, 150), 2, cv2.LINE_AA)
    for x, y in ((900, 200), (300, 150), (1500, 600)):     # 연결선 위에 커넥터를 다시 그림 (다빈치와 같은 순서)
        node(x, y)
    return canvas


def test_first_node_follows_source_connection():
    from neatauto.vision import first_node
    x, y, how, n = first_node(_node_canvas())
    assert how == "연결" and n == 3
    assert 900 < x < 1050 and 200 < y < 300          # 가장 왼쪽(B) 이 아니라 소스에 연결된 A
