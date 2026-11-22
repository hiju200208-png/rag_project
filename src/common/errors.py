"""단계별 실패. 예외를 상태(retrieval_error · generation_error · timeout)로 바꾸는 곳은
파이프라인 진입부(src/generation/answer.py) 한 곳뿐이다. 실패를 근거 부족으로 바꾸지 않는다."""


class RetrievalError(RuntimeError):
    pass


class GenerationError(RuntimeError):
    pass
