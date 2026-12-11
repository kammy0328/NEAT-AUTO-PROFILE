# Neat Auto Profile

DaVinci Resolve 컬러 페이지에서 **Neat Video Auto Profile 을 클립마다 자동으로** 실행하는 Windows 앱.

## 준비 (처음 한 번)

1. **DaVinci Resolve Studio** 환경설정 > 시스템 > 일반 > **외부 스크립트 사용(External scripting using): 로컬(Local)**
2. 클립마다 Neat Video OFX 가 들어간 노드의 라벨을 **`NR`** 로 지정
3. 컬러 페이지에 **OpenFX 패널(Settings 탭)** 과 **노드 에디터**가 보이게

## 사용

1. `NeatAutoProfile.exe` 실행 → 화면 오른쪽 위에 오버레이가 뜸 (드래그로 이동, 위치 기억)
2. 컬러 페이지에서 시작할 클립 선택 → **시작**
3. 끝까지 자동 진행. **일시정지**(지금 클립 끝나고 멈춤) / **중지**(지금 Neat 창 Cancel 후 멈춤)

실행 중에도 마우스를 쓸 수 있습니다. 클릭하는 순간에만 커서가 이동했다가 원래 자리로 돌아옵니다.

## 클립마다 하는 일

1. 다빈치 API 로 지금 클립에 `NR` 노드가 있는지 확인 (없으면 건너뜀)
2. 노드 에디터에서 `NR` 라벨을 찾아 그 노드 클릭 (클립마다 위치가 달라도 찾음)
3. Prepare Noise Profile → Neat 창에서 Auto Profile → Apply
4. ↓ 로 다음 클립. 다빈치 API 로 선택 클립이 안 바뀌면 마지막 클립 → 끝

## NR 노드가 없는 클립

**NR 노드가 없으면 맨 앞에 추가** (기본 켜짐):
1. 처음 처리한 NR 노드를 Ctrl+C 로 복사해 둠
2. NR 없는 클립에서 **맨 앞 노드** 선택 → **Shift+S** (앞에 시리얼 노드) → **Ctrl+V**
   맨 앞 노드 = 노드 에디터의 소스 입력(왼쪽 초록 점)에서 연결선이 이어진 노드 (노드 번호와 무관)
3. 다빈치 API 로 노드 수 · 맨 앞 노드의 Neat 를 확인한 뒤 Auto Profile 진행

다른 자리에 라벨 없는 Neat 노드가 이미 있으면 손대지 않고 건너뜁니다.
NR 노드가 있는 클립에서 시작해야 합니다 (복사할 원본이 필요).

## 프레임 고르기 (검은 화면 · 페이드 인)

**검은 화면 건너뛰기 · 밝고 노이즈 많은 프레임에서 프로파일** (기본 켜짐):
- 다빈치 API 로 클립의 원본 파일과 사용 구간을 받아, 앱이 원본에서 프레임 8장을 직접 읽어 밝기 · 노이즈를 잰다
- 전부 거의 검으면 **건너뜀**
- 아니면 가장 밝은 샘플의 80% 이상 밝은 프레임 중 **노이즈가 가장 큰 프레임**으로 재생헤드를 옮긴 뒤 Auto Profile
  (페이드 인 · 조명 변화가 있어도 밝아진 뒤 기준)
- 다음 클립들은 Neat 가 처리하는 동안 미리 분석해 둠
- 원본을 읽지 못하면(RAW 등) 지금 프레임 그대로 진행

## Apply 확인 · 전체 검사

- Apply 후 OpenFX 패널의 **Adjust Filter Settings** 가 켜졌는지(프로파일 적용됨) 확인. 안 켜졌으면 그 클립을 한 번 더, 그래도 안 되면 멈춤
- **전체 검사** 버튼: 타임라인 첫 클립부터 모든 NR 노드의 적용 여부를 확인. 적용 안 된 컷은 Tan 표시를 지움
  → **처리 안 한 클립만** 으로 다시 시작하면 그 컷들만 처리

## 처리 표시 · 이어하기

- 처리한 클립은 **클립 컬러가 Tan** 으로 바뀝니다.
- **처리 안 한 클립만** (기본 켜짐): Tan 클립은 건너뜁니다. 중간에 멈췄다가 다시 시작해도 안 한 클립만 처리합니다.
- 10클립마다 · 끝날 때 프로젝트를 저장합니다.

## 자동 처리 / 멈춤

| 상황 | 동작 |
|---|---|
| "The selected area is small" 확인창 | **Use the small area** 누르고 계속 |
| "cannot automatically find a large uniform area" 확인창 | **Continue building profile** 누르고 계속 |
| Neat **Internal Error** | 확인 → 프로젝트 저장 → **다빈치 자동 재시작** → 앱도 새로 실행 → 같은 프로젝트 · 타임라인 · 클립에서 이어서 |
| 재시작 후 OpenFX 패널이 Library 탭 | Settings 탭을 눌러서 계속 |
| 다빈치 크래시 · 90초 이상 무응답 | **다빈치 자동 재시작** 후 이어서 (마지막 저장 이후 작업은 Tan 표시도 없어서 다시 처리) |
| 재시작이 3번을 넘김 | 알림 후 멈춤 |
| 처음 보는 창 · 오류창 · 시간 초과 | 알림 후 그 상태로 멈춤 |
| NR · 버튼을 못 찾음 | 그 순간 화면을 `debug\*.png` 로 저장하고 멈춤 |

로그: exe 옆 `NeatAutoProfile_log.txt`

## 화면 배율

버튼 이미지는 4K · 배율 200% 화면에서 떴습니다. 다른 배율이면 비율에 맞춰 크기를 바꿔 찾습니다.

## 빌드

`main` 에 푸시하면 GitHub Actions 가 `NeatAutoProfile.exe` 를 만듭니다 (Actions 아티팩트).
`v*` 태그를 푸시하면 Releases 에 exe 가 올라갑니다.

```
pip install -r requirements-dev.txt
pytest -q
pyinstaller packaging/neatauto.spec --noconfirm --clean
```
