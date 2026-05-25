# 물품검사(수)조서 HWPX 생성기

## 실행

Windows에서 더블클릭:

`C:\coding\hwpx-item-inspection\run.bat`

또는 WSL 터미널:

```bash
cd /mnt/c/coding/hwpx-item-inspection
uv run --with fastapi --with uvicorn --with jinja2 --with python-multipart --with pillow uvicorn app:app --host 0.0.0.0 --port 8000
```

브라우저:

`http://localhost:8000`

## 사용법

1. 지출문서가 있으면 `지출문서 업로드`에서 파일을 선택하고 `정보 추출`을 누릅니다.
2. 자동 입력된 기본정보, 계약정보, 물품내역, 검수 체크 내용을 확인합니다.
3. 문서번호는 비워둡니다. HWPX 생성 시 서버에서 자동 부여됩니다.
4. 검수사진을 업로드합니다. 사진을 올리지 않으면 원본 사진을 유지합니다.
5. `HWPX 생성·다운로드` 버튼을 누릅니다.
6. 내려받은 HWPX를 한글에서 열어 최종 확인합니다.

## Vercel 배포

이 프로젝트는 FastAPI 앱을 Vercel Python Runtime으로 배포할 수 있도록 `vercel.json`과 `requirements.txt`를 포함합니다.

```bash
vercel
vercel --prod
```

주의: Vercel은 서버리스 환경이라 `output/`과 작성 이력은 영구 저장되지 않습니다. 로컬 실행 시에는 기존처럼 `output/`과 `data/history.json`을 사용합니다.

## 저장 위치

생성된 파일은 다운로드와 별개로 아래 폴더에도 저장됩니다.

`C:\coding\hwpx-item-inspection\output`

## 주의

- 원본 서식은 `templates/source.hwpx`로 보존됩니다.
- HWPX 내부 XML과 이미지를 치환하는 방식이라 한글 프로그램에서 최종 육안 확인은 권장합니다.
