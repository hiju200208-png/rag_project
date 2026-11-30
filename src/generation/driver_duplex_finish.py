"""Keep the Windows driver's automatic/manual completion branch with its setup instructions."""
import re

from src.common.model_codes import recognition
from src.common.schemas import RUNNER_EVIDENCE_LIMIT
from src.generation.derived_reasoning import _eligible


_SETUP = re.compile(r"양면인쇄 또는 양면인쇄\(수동\) 옵션을 선택합니다\..*?"
                    r"양면인쇄\(수동\) 제품이 용지의 한쪽 면에 모든 짝수 번호 페이지를 먼저 인쇄합니다\. "
                    r"그런 다음 프린터 드라이버는 용지를 다시 넣으라고 지시", re.DOTALL)
_FINISH = re.compile(r"(?m)^\d+\. 다음 중 하나를 수행합니다\.\s*"
                     r"• 자동 양면 인쇄의 경우 확인[을를] 다시 클릭한 다음 인쇄 작업을 완료합니다\.\s*"
                     r"• 수동 양면 인쇄의 경우 확인[을를] 다시 클릭하고 화면 지침을 따릅니다\.")


def repair(question, models, text, evidence, ranked):
    if (len(models) != 1 or not re.search(r"Windows|윈도우", question, re.I) or "드라이버" not in question
            or not re.search(r"자동\s*양면", question)
            or not re.search(r"다른\s*양면\s*옵션|수동\s*양면|양면\s*인쇄\s*\(수동\)", question)
            or not re.search(r"동작|작동|차이|어떻게|방법|순서|절차", question)):
        return None
    model = models[0]
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != (model,):
        return None
    setup = [c for c in evidence if _eligible(c, model) and c.document_id.startswith("MAN-")
             and c.chunk_type == "procedure" and (c.section or "").endswith(" > 용지 양면에 인쇄(Windows)")
             and f"[{c.chunk_id}]" in text and _SETUP.search(c.text)]
    if len(setup) != 1:
        return None
    anchor = setup[0]
    branch = [c for c in ranked if _eligible(c, model) and c.chunk_type == "procedure"
              and (c.document_id, c.source_url, c.version, c.section) ==
              (anchor.document_id, anchor.source_url, anchor.version, anchor.section)
              and c.pdf_page >= anchor.pdf_page and _FINISH.search(c.text)]
    if len(branch) != 1:
        return None
    finish = branch[0]
    cite = f"[{finish.chunk_id}]"
    option_lines = [line for line in text.splitlines()
                    if f"[{anchor.chunk_id}]" in line and "짝수" in line and "수동" in line
                    and re.search(r"다시\s*(?:넣|삽입)|재급지", line)]
    if len(option_lines) != 1:
        return None
    confirmed = option_lines[0]
    if cite in text:
        # A draft can cite a real retrieved source that was outside its generation context.
        # Restore only the citation on the claim which this specific continuation supports.
        if cite not in confirmed or text.count(cite) != 1 or not re.search(r"화면\s*지[시침]", confirmed):
            return None
        if any(c.chunk_id == finish.chunk_id for c in evidence):
            return None
        revised = text
    elif re.search(r"확인[을를]?\s*다시\s*클릭", confirmed) and re.search(r"화면\s*지[시침]", confirmed):
        revised = text.replace(confirmed, f"{confirmed} {cite}", 1)
    else:
        revised = (text + "\n자동 양면 인쇄는 확인을 다시 클릭한 다음 인쇄 작업을 완료하고, "
                   f"수동 양면 인쇄는 확인을 다시 클릭하고 화면 지침을 따릅니다. {cite}")
    sources = list({c.chunk_id: c for c in [*evidence, finish]}.values())
    pages = {(c.document_id, c.pdf_page) for c in sources if f"[{c.chunk_id}]" in revised}
    return (revised, sources) if len(pages) <= RUNNER_EVIDENCE_LIMIT else None
