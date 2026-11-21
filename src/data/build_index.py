"""PDF 2종 → data/processed/chunks.jsonl → index/ (벡터 + BM25). 명령 하나로 재생성. 2일차.

사용(예정): python -m src.data.build_index
순서: verify_sources → parse_pdf → chunk + model_tagger → 색인
"""
