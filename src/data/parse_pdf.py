"""PDF → 쪽별 텍스트 블록·표·각주 (data/processed/<document_id>/pages.jsonl). 2일차.

pdf_page는 PDF 파일 첫 장부터 1로 센다. 인쇄 쪽수는 printed_page로 따로 둔다.
한 쪽에 여러 모델군 구간이 있으면(예: 잉크젯 PDF 320쪽 하단) 블록 위치(y)를 남겨 구간을 나눌 수 있게 한다.
"""
