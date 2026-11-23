"""줄바꿈 자리 띄어쓰기 판단 (PR #2 리뷰 3번). 원문 PDF에서 가져온 실제 줄 경계 사례."""
import pytest

pytest.importorskip("kiwipiepy")

from src.data.spacing import needs_space  # noqa: E402

SPACE = [  # 원문에 띄어쓰기가 있는 경계
    ("도중에 컴퓨터에서 인쇄할 수", "있습니다. 컴퓨터에서"),  # 잉크젯 PDF 14쪽
    ("본 제품이 복사 중이거나 용지에", "팩스를 수신 중일 경우"),  # 잉크젯 PDF 14쪽
    ("구입하기 전에 반드시 허용되는", "용지에 대한 정보를 읽고"),  # 잉크젯 PDF 14쪽
    ("SSID(네트워크 이름) 및", "네트워크 키(암"),  # 레이저 PDF 279쪽
]
NO_SPACE = [  # 낱말 중간에서 줄이 바뀐 경계
    ("두꺼운 용지가 걸린 용지를 밀어 내면 걸", "린 용지를 제거합니다."),  # 잉크젯 PDF 320쪽
    ("광택지와 같이 … 용지를 수동 이", "송 슬롯에 깊숙히 삽입합니다."),  # 잉크젯 PDF 320쪽
    ("이 정보는 구성을 계속하", "기 전에 필요합니다."),  # 레이저 PDF 279쪽
    ("적어둔 네트워크 키를 입력합니", "다."),  # 레이저 PDF 279쪽
]


@pytest.mark.parametrize("prev, nxt", SPACE)
def test_keeps_space(prev, nxt):
    assert needs_space(prev, nxt)


@pytest.mark.parametrize("prev, nxt", NO_SPACE)
def test_joins_split_word(prev, nxt):
    assert not needs_space(prev, nxt)