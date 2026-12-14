# Multi-Run Apps

`multi-run-apps` là control panel và process registry để chạy nhiều ứng dụng cục bộ từ System Tray trên Windows hoặc từ CLI/TUI trên Linux.
<img width="648" height="520" alt="{726DBEEE-F798-435E-B871-A29D4FB4F918}" src="https://github.com/user-attachments/assets/ae9943b5-945a-4caf-9155-ad5fce6b9c9b" />

Launcher không quyết định vòng đời của ứng dụng chỉ vì cửa sổ launcher đang mở. Mỗi lần Start trong chế độ `subprocess` tạo một supervisor riêng cho run đó. Supervisor giữ process tree, IPC và log handles; launcher có thể Restart, Exit hoặc bị đóng mà ứng dụng vẫn tiếp tục chạy.

<img width="664" height="830" alt="{A2498988-CF13-4303-ACDB-C3D11863A281}" src="https://github.com/user-attachments/assets/4e8bd747-3387-4352-a6b5-25cb641d03ce" />


## Hành vi vòng đời

### Restart, Exit và launcher crash

- **Restart Launcher** chỉ thay launcher hiện tại bằng launcher mới.
- **Exit Launcher** chỉ thoát launcher.
- Launcher bị crash hoặc bị kết thúc từ Task Manager không tự dừng ứng dụng.
- Không thao tác nào ở trên gửi Stop tới các supervisor đang chạy.

Khi launcher mở lại, nó đọc runtime registry và reconnect tới các supervisor còn hợp lệ. Một run được khôi phục giữ nguyên:

- `run_id`;
- PID và creation-time identity của supervisor;
- process tree của ứng dụng;
- thời điểm bắt đầu dùng để tính uptime;
- đường dẫn stdout/stderr log.

Tray hiển thị trạng thái đã khôi phục ngay khi khởi động, không cần thao tác reload thủ công.

### Stop, Stop từng instance (`multi_run: true`) và Stop All Apps

- **Stop** là thao tác chủ động cho một app hoặc một instance đang chạy. Lệnh stop chạy trong background command worker nên Qt UI vẫn phản hồi.
- Khi một app có `multi_run: true` và đang chạy nhiều instance cùng lúc, **dashboard tự động tách mỗi instance đang chạy thành một dòng riêng biệt** (`<Tên app> #1`, `<Tên app> #2`, ...) với `PID`, `uptime`, một nút **Logs** hợp nhất stdout/stderr và nút **Stop** độc lập. Nhấn **Stop** trên dòng nào sẽ chỉ tắt đúng `run_id` của dòng đó mà không ảnh hưởng tới các instance khác đang chạy của cùng ứng dụng.
- **Stop All Apps** gửi từng app vào cùng worker, loại bỏ request trùng theo app ID và không block GUI thread.
- Stop thử graceful shutdown trước, chờ tối đa `close_timeout`, sau đó force-close complete process tree nếu cần.
- Supervisor xác minh PID cùng process creation time; không kill process chỉ dựa trên PID.
- Log cuối cùng vẫn được giữ lại sau khi run dừng.

### Trạng thái Orphaned

Một run có thể được đánh dấu **Orphaned** khi launcher không xác minh được supervisor nhưng vẫn có dấu hiệu process gốc còn sống hoặc identity không chắc chắn.

Ở trạng thái này launcher xử lý bảo thủ:

- không tự kill process không được xác minh;
- không tự tạo một run `auto_start` trùng;
- không cho non-`multi_run` mở thêm run;
- hiển thị rõ trạng thái. Menu chuột phải có **Recover Orphaned** chỉ khi trạng thái này xuất hiện; người dùng phải xác nhận, sau đó launcher đối chiếu PID, creation-time và command line trước khi đóng chính xác process tree của phiên đó. Nếu không xác minh được, Recovery sẽ từ chối mà không kill theo tên `python.exe`.

## Thứ tự startup và auto-start

Launcher khởi động theo thứ tự:

```text
acquire single-instance lock
-> load config
-> initialize registry-backed session manager
-> reconcile existing supervisors
-> build recovered UI
-> evaluate auto_start
```

Sau khi khôi phục các phiên cũ, Auto start chỉ tạo phiên mới khi **chưa có phiên cùng app và args** ở trạng thái `Starting`, `Running`, `Stopping` hoặc `Orphaned`. Với `multi_run: true`, mỗi profile khác args có thể được khởi động độc lập, nhưng không tự tạo phiên trùng.

`auto_start` là **một cơ chế duy nhất** ở cả app cha và child profile:
- Nếu không có `profiles`, `auto_start` của app cha quyết định có tự Start một phiên với `args` cấp app hay không.
- Nếu có `profiles`, mỗi profile tương ứng một child khi chạy. `profiles[].auto_start` **ghi đè** `auto_start` của app cha, kể cả khi đặt `false`. Profile không khai báo cờ sẽ **kế thừa** cờ của app cha.
- **Không tạo thêm child ngầm** từ `args` cấp app khi đã có profiles. Chỉ các profile có giá trị hiệu lực `true` mới được Start, và chỉ khi chưa có phiên đang Starting/Running/Stopping/Orphaned với cùng `args`.
- `multi_run: true` cho phép nhiều child độc lập; `multi_run: false` chỉ được có một profile Auto start hiệu lực. Khi lưu một profile `auto_start: true` trong chế độ single-run, các profile còn lại được đặt `false`.
- Chỉ dùng tên `auto_start` ở app và từng profile; không có cơ chế tự khởi động thứ hai.


Các nguồn Start từ tray, auto-start, CLI và TUI đi qua cùng một reservation path. Với non-`multi_run`, launcher giữ app lock ngắn chỉ đến khi run `Starting` đã được ghi bền vững, nên hai request đồng thời hội tụ thành đúng một run. `multi_run: true` vẫn cho phép nhiều Start chủ động có chủ đích.

## Cấu hình

`setting.yaml.sample` trong repository mô tả các field được hỗ trợ và default khuyến nghị. `setting.yaml` là cấu hình riêng của từng máy và bị Git bỏ qua. Khi cài mới, copy sample thành `setting.yaml`; app chỉ cần override các field khác global/default.

Mỗi app bắt buộc có `name` và `command`. `path` là working directory, tương đương việc `cd` vào thư mục trước khi chạy command.

Không có field `params`. Launcher không đọc `params`; mọi flag, option hoặc positional argument phải đặt trong `args`. Nên dùng dạng list. Mỗi phần tử được nối **nguyên văn** vào cuối `command` bằng một dấu cách. App không có tham số vẫn nên ghi rõ `args: []`.

```yaml
global:
  log_dir: "./logs"
  session: "subprocess"
  multi_run: false
  environment: "app"

apps:
  - id: "auto-suggest"
    name: "Auto Suggest"
    path: "E:/python_project/auto-suggest/"
    command: "uv run main.py"
    args:
      - "--repo E:/python_project"
      - "--port 8000"
    enabled: true
    auto_start: true
    multi_run: false
    args_edit: false
    close_timeout: 5.0
    os: "win11"
```

Lệnh thực tế:

```text
cd E:/python_project/auto-suggest/
uv run main.py --repo E:/python_project --port 8000
```

### Các trường app

| Trường | Mặc định | Ý nghĩa |
|---|---:|---|
| `id` | slug tạo từ `name` | Stable app ID dùng cho registry và thư mục log. Nên khai báo rõ và phải duy nhất. |
| `name` | bắt buộc | Tên hiển thị và tên dùng bởi CLI. |
| `path` | thư mục chứa file config | Working directory của command. |
| `command` | bắt buộc | Câu lệnh chạy qua shell hệ thống. |
| `args` | `[]` | Chuỗi hoặc danh sách fragment nối nguyên văn vào command. Dùng field này cho flag/option/positional argument; không có field `params`. |
| `enabled` | `true` | Cho phép app xuất hiện và được điều khiển. |
| `auto_start` | `false` | Mặc định Auto start của app; từng `profiles[].auto_start` có thể ghi đè, vắng mặt thì kế thừa. |
| `multi_run` | giá trị global | Cho phép các thao tác Start chủ động tạo nhiều run và tách dòng riêng trên dashboard khi có nhiều instance đang chạy. |
| `environment` | giá trị global | `app`: environment sạch theo repo/working directory; `launcher`: kế thừa environment của multi-run-apps. |
| `args_edit` | `false` | Start thủ công mở popup có chọn profile, sửa args và checkbox Auto start cạnh OK/Cancel. Khi `false`, Start trực tiếp không popup. |
| `profiles` | không khai báo | Tối đa **4** profile `{id, args, auto_start?}` / app. `auto_start` thiếu thì kế thừa cha, `false` ghi đè cha. Chạy args mới tự lưu; khi đầy, thay profile cũ nhất. Có backup YAML trong `.runtime/config-backups/`. |
| `close_timeout` | `5.0` giây | Thời gian graceful Stop trước khi force-close complete tree. Phải lớn hơn 0. |
| `os` | mọi OS hỗ trợ | Lọc theo `win`, `windows`, `win10`, `win11`, `linux`, `ubuntu` hoặc `debian`. |

### Các trường global

| Trường | Giá trị khuyến nghị | Ý nghĩa |
|---|---:|---|
| `log_dir` | `"./logs"` | Thư mục log theo từng run; path tương đối tính từ thư mục chứa file YAML. |
| `session` | `"subprocess"` | Backend chạy app. Dùng `"subprocess"` trên Windows/Linux; `"tmux"` chỉ có hiệu lực trên Linux. |
| `multi_run` | `false` | Giá trị fallback cho app không khai báo `multi_run`. |
| `environment` | `"app"` | Default environment cho app chạy bằng backend `subprocess`; app có thể override thành `"launcher"`. |

`environment: "app"` là lựa chọn mặc định và khuyến nghị. Launcher loại các biến runtime nội bộ của `uv run multi.py` trước khi chạy app, trong khi vẫn giữ `path` làm working directory; vì vậy `uv run ...` sẽ resolve Python/project environment của chính repo. `environment: "launcher"` giữ environment của multi-run-apps và phù hợp khi command dùng trực tiếp `python`, executable hoặc CLI đã cài trong launcher environment. Launcher không rewrite command: nếu command vẫn là `uv run ...`, `uv` vẫn có quyền resolve project theo `path`, nên không nên dùng cách đó để yêu cầu shared environment.

Các path tương đối được resolve từ thư mục chứa file config.

### Nhận diện process trên Windows

Launcher dùng `id` hiện có của app làm process label; không cần thêm field cấu hình. Managed bootstrap mang `--app-id <id>` trong command line và app con kế thừa `MULTI_RUN_APP_ID` cùng `MULTI_RUN_RUN_ID`.

Windows Task Manager không cho một launcher generic đổi image name của interpreter từ `python.exe` thành tên tùy ý mà không thay executable. Vì vậy để phân biệt các Python process, dùng **Details -> Command line** hoặc Process Explorer: bootstrap của mỗi run hiển thị `--app-id <id>`, còn Python của repo thường hiển thị path `.venv` và script. Dashboard vẫn là nguồn điều khiển chính: tên app, PID và Start/Stop/Stop All được map tới Job Object của run, không dựa vào tên `python.exe`.

`PID` trong dashboard là PID đại diện ổn định của managed bootstrap, không nhất thiết là PID của Python cuối cùng do `uv` chạy. Trên Windows, một venv/uv-managed interpreter có thể xuất hiện thành nhiều `python.exe` trong process tree; toàn bộ cây vẫn thuộc cùng Job Object và được Stop cùng nhau.

## Thao tác trong tray

Chuột phải icon tray mở `TrayPanelWindow`, một cửa sổ Qt độc lập thay vì nhét widget tương tác vào `QMenu`. Tray panel được đặt sát mép phải của usable screen đang chứa tray icon, với các nút trên từng dòng và thanh tác vụ dưới cùng được bố trí gọn gàng trên một hàng ngang.

- nhấp trái tên app để mở working directory của app;
- nhấp phải tên app, phím Menu hoặc `Shift+F10` mở popup riêng có **Run with terminal**, **Open terminal here** và **Restart** cho đúng phiên; khi gặp Orphaned mới xuất hiện **Recover Orphaned**;
- **Run with terminal** chạy `command + args` trong YAML bằng terminal độc lập, không tạo run ID và không thuộc quản lý Start/Stop/log của launcher;
- terminal được khởi chạy với `cwd` đúng working directory của app, không thay đổi working directory toàn cục của launcher;
- **Open Config** mở đúng file YAML mà launcher hiện tại đang dùng;
- **Stop All Apps**, **Restart Launcher** và **Exit Launcher** giữ nguyên chức năng tương ứng;
- phím `Escape` ẩn tray panel.

Click bên ngoài tray panel, hover-log popup và app-context popup sẽ ẩn toàn bộ UI transient. Click bên trong label, row, filter, log text, scrollbar hoặc app-context popup không làm tray panel tự đóng. Các cửa sổ log đã **PIN** không bị đóng bởi outside click.

### Cách viết `args`

```yaml
# Không có tham số
args: []

# Có nhiều flag/option
args:
  - "--port 8000"
  - "--host 127.0.0.1"
  - "input.txt"
```

Các phần tử không bị parse thành token lần nữa. Quote, pipe và shell operator được giữ nguyên, ví dụ `"--title \"Two words\""` hoặc `"&& echo done"`. Vì vậy cần viết đúng cú pháp mà shell đích sẽ nhận.

Cùng cơ chế này dùng được cho CLI bất kỳ, không cần adapter riêng:

```yaml
- name: "Codex task"
  path: "E:/work/project"
  command: "codex"
  args:
    - "--model gpt-5"
    - "--sandbox workspace-write"
    - 'exec "Fix the failing tests"'

- name: "Gemini review"
  path: "E:/work/project"
  command: "gemini"
  args:
    - "--model gemini-2.5-pro"
    - '--prompt "Review this repository"'
```

Đây chỉ là ví dụ `command + args`; launcher không gọi API và không có logic riêng cho Codex hoặc Gemini.

## Chỉnh args cho một run

Khi `args_edit: true`, nút **Start** trong tray GUI mở argument editor:

- Chưa có profile: nhập args và Start để tự tạo profile đầu tiên. Có một profile: hiện tên profile kèm nút **New profile**; có từ hai profile: hiện danh sách xổ để chọn profile hoặc **+ New profile**.
- Chọn profile đã lưu rồi nhấn **OK** để chạy ngay, hoặc sửa args rồi nhấn **OK** để cập nhật đúng profile đó. Chọn **New profile** để tự lưu cấu hình mới khi chạy. Cùng args đã lưu sẽ sử dụng lại profile tương ứng, tránh tạo bản trùng.
- **Mỗi app tối đa 4 profile.** Nếu chạy với bộ args mới khi đã đủ 4, profile **cũ nhất trong danh sách** bị thay bằng profile mới (FIFO). Đây chỉ là thay cấu hình đã lưu, không dừng app con đang hoạt động.
- Checkbox **Auto start** nằm cùng hàng với **OK / Cancel**. App cha cung cấp giá trị mặc định; cờ được chọn riêng ở child sẽ ghi đè. Profile không có cờ riêng vẫn kế thừa mặc định sau khi chạy hoặc chỉnh args. Chỉ nhấn OK mới ghi YAML và tạo bản sao ở `.runtime/config-backups/`.
- Preview dùng cùng formatter với runtime, giữ nguyên quote, pipe và shell operator;
- Cancel không ghi YAML, không tạo run. Nếu lưu lỗi thì không Start;
- CLI/TUI dùng `args` cấp app khi Start thủ công; **Auto start của GUI** dùng args của từng profile nếu có profiles. `multi_run: true` cho phép nhiều child cùng app.

`args_edit: false` bỏ qua popup và vẫn Start trực tiếp. Tính năng tự lưu profile chỉ bật khi có dialog. Cấu hình cũ không có `profiles` tiếp tục hoạt động như trước.

Ví dụ hai cổng riêng trong một app:

```yaml
- id: lantern
  name: Lantern
  path: "C:/Users/DuongNH66/Desktop/git/lantern"
  command: "uv run main.py"
  args: []
  enabled: true
  auto_start: true  # mặc định cho profile nào không khai báo auto_start
  multi_run: true
  args_edit: true
  profiles:
    - id: port-9999
      args: ['--port 9999 --root "C:/Users/DuongNH66/Desktop/git"']
      auto_start: true   # ghi đè trực tiếp, child 9999 được chạy
    - id: port-9998
      args: ['--port 9998 --root "C:/Users/DuongNH66/Desktop/git"']
      auto_start: false  # ghi đè, child 9998 KHÔNG tự chạy
    - id: port-9997
      args: ['--port 9997 --root "C:/Users/DuongNH66/Desktop/git"']
      # không khai báo auto_start => kế thừa true từ cha; tự chạy

```

Đừng lặp cùng một tham số trong cả `command` và `args` vì launcher ghép chúng nguyên văn.

Với `multi_run: false`, launcher kiểm tra trạng thái trước khi mở editor. App đang `Starting`, `Running`, `Stopping` hoặc `Orphaned` sẽ không mở dialog. Với `multi_run: true`, mỗi Start thủ công có thể tạo run riêng với args, dòng hiển thị trên dashboard và log riêng.

## Command và shell

Viết command như khi dùng terminal:

```yaml
command: "conda activate ana11 && python main.py"
```

Cách ít phụ thuộc shell hơn:

```yaml
command: "conda run -n ana11 python main.py"
```

Có thể nối nhiều lệnh:

```yaml
command: "python prepare.py && uv run main.py"
```

Trên Windows, command chạy qua `cmd.exe`. Trên Linux, command chạy qua shell do Python cung cấp.

## Phạm vi tương thích

Launcher phù hợp với phần lớn ứng dụng có thể khởi động bằng command shell: CLI, local server, Python/Node/UV/Conda command và executable GUI thông thường. Không thể cam kết cho mọi app: ứng dụng UWP/Store, service cần quyền đặc biệt, chương trình tự tách khỏi process tree, ứng dụng bắt buộc terminal tương tác hoặc launcher chống cheat có thể cần cấu hình và kiểm tra riêng.

## Runtime registry và log

Runtime records nằm trong `.runtime/` và được ghi atomic. Chúng lưu `run_id`, supervisor/root identity, state, command, args, timestamps và log paths để launcher mới reconnect an toàn.

`.runtime/hot-index-v1.json` là index dẫn xuất nhỏ chỉ chứa run active và run mới nhất theo app. Status, duplicate check, auto-start, Stop, reconnect và reconciliation đọc index rồi mở đúng run record cần thiết, không quét toàn bộ lịch sử ở hot path. Nếu index thiếu, hỏng, có dirty marker hoặc cũ hơn runtime records, launcher tự rebuild một lần từ các full record. Full run record và process identity đã xác minh vẫn là nguồn sự thật cho Stop và recovery; xóa index không làm mất lịch sử.

Tray chỉ theo dõi runtime khi panel đang hiện: một directory watcher, debounce 100 ms và fallback 3 giây. Khi panel ẩn, watcher không giữ path, các timer status dừng và không có status polling. Pinned log vẫn chỉ chạy reader riêng của chính cửa sổ pin, không kích hoạt global runtime refresh.

Mỗi run có hai file log riêng:

```text
logs/<app_id>/<run_id>.out.log
logs/<app_id>/<run_id>.err.log
```

Supervisor giữ log handles, vì vậy log tiếp tục được ghi khi launcher Restart, Exit hoặc crash. Tray dùng đúng `run_id` của dòng instance đang chọn (hoặc run active/historical mới nhất) làm log target. `BoundedLogReader` duy trì bộ nhớ đệm LRU đa mục giúp chuyển đổi qua lại giữa `stdout`/`stderr` và giữa nhiều instance `multi_run` tức thì mà không cần đọc lại đĩa khi file không đổi.

## Inline live logs

Hover trên nút **Logs** (gộp stdout và stderr) mở một popup độc lập tại vị trí cố định ngay phía trên tray panel. Tray panel và transient log popup đều nằm sát mép phải của usable screen. `LogPopupWindow` là top-level window riêng và chỉ sở hữu một `InlineLogPanel`, bất kể config có bao nhiêu app. Việc mở, chuyển stream hoặc ẩn popup không thay đổi geometry của tray panel và không rebuild app rows. Click nút mở ngay cửa sổ Logs; chuột phải mở file output vật lý. Để xem lỗi và output cùng lúc chỉ cần một cửa sổ.

Flow hiển thị được tách thành các block:

```text
HoverLogButton
-> LogHoverController (debounce 80 ms, ownership, lifecycle)
-> LatestLogReader (background thread, latest-wins)
-> LogPopupWindow
-> InlineLogPanel (render/filter/scroll only)
```

Mọi thao tác path và file I/O chạy trong worker. Khi rê nhanh qua nhiều nút, pending request cũ bị thay thế và snapshot stale bị bỏ qua. Khi chuyển target, popup giữ nội dung hiện tại với trạng thái `Loading…`, sau đó thay document đúng một lần khi snapshot mới về. Chu kỳ refresh live là 500 ms.

Popup có các điều khiển:

- Mặc định hiển thị cả hai luồng trong một cửa sổ, từng dòng có nhãn `[OUT]` hoặc `[ERR]`. Đây là hai file tách biệt nên **không khẳng định thứ tự thời gian tuyệt đối giữa hai luồng**. Trên popup có thanh ngang nhỏ `Port | Args | PID`; Port lấy từ tham số `--port` nếu có, **không phải kiểm chứng cổng đang lắng nghe**;
- **Lines** mặc định **100 dòng**, cho phép **10–5000**;
- **Filter** dùng các term literal, không phải regex và không render HTML;
- **PIN** tạo một native live-log tool window độc lập. Nhấn **UNPIN** hoặc nút Close native trên chính window đó để bỏ ghim đúng app/stream.

Pinned logs tiếp tục refresh mỗi 500 ms ngay cả khi tray panel đã ẩn và không bị outside click đóng. Mỗi pinned window có thể move và resize tự do bằng title bar và viền native của hệ điều hành. Vị trí mặc định của pin mới ưu tiên sát mép phải để các pin không chồng lên nhau khi còn đủ chỗ; launcher không tự động reset geometry đã được người dùng điều chỉnh khi mở lại tray, refresh config, pin thêm hoặc unpin window khác. Chỉ window bị mất hoàn toàn khỏi các usable screen mới được đưa trở lại vùng nhìn thấy. Pinned geometry chỉ tồn tại trong phiên launcher hiện tại; filter, line count và stream vẫn dùng preference hiện có. Pinned logs dùng chung một background reader có pending request riêng theo `(app_id, stream)`, không tạo một worker thread cho mỗi window.

Filter có thể viết `alpha,beta,!drop-me` hoặc `[alpha,beta,!drop-me]`. Dòng được giữ khi chứa ít nhất một positive term; term có tiền tố `!` loại dòng. Positive term được highlight trên nguyên văn log. Dấu phẩy bên trong term không được hỗ trợ.

Khi viewport đang ở cuối, log mới tự follow và trạng thái là `Live`. Cuộn lên sẽ giữ vị trí đọc và đổi trạng thái thành `Live paused while scrolled`; cuộn về cuối tự tiếp tục follow. Selection, caret và kết quả copy được giữ qua append tương thích.

Mỗi app lưu riêng line count, filter và stream gần nhất trong `.runtime/ui-log-preferences.json` nằm cạnh file config. File này được ghi atomic. Config thiếu/hỏng dùng default; lỗi đọc I/O không được phép ghi đè preference hợp lệ đang có.

## Cài đặt và chạy

Tạo cấu hình local một lần:

```powershell
Copy-Item setting.yaml.sample setting.yaml
```

Linux/macOS shell:

```bash
cp setting.yaml.sample setting.yaml
```

```bash
uv sync
```

Windows tray:

```powershell
.\run.bat
```

Hoặc nhấp đúp `multi_run.vbs` để mở launcher ẩn. Cả hai dùng đúng `.venv\Scripts\python.exe` của dự án; nếu chưa có `.venv`, `run.bat` dùng `uv run python multi.py` để tạo môi trường. Không dùng `uv run multi.py` vì uv có thể coi đó là script riêng và không nạp các thư viện dự án. Nếu khởi động ẩn gặp lỗi, xem `.runtime\launcher-startup.log`.

Linux/CLI:

```bash
./run.sh
uv run python cli.py list
uv run python cli.py status
uv run python cli.py start "Tên ứng dụng"
uv run python cli.py stop "Tên ứng dụng"
uv run python cli.py stop "Tên ứng dụng" --run-id <run_id>
uv run python cli.py cleanup --keep 50
```

Launcher dùng `.runtime/launcher.lock` để ngăn hai launcher hoạt động đồng thời.

## Bundled tools và plugin cục bộ

`tools/copy-content/` là bundled tool của `multi-run-apps` và được version cùng repository. `setting.yaml.sample` dùng path tương đối `./tools/copy-content` cùng `uv run copy-content.py`, nên sau khi clone và copy sample config có thể chạy ngay mà không cần tạo Conda env hoặc sửa args.

Các file state/output của Copy-Content như `copy-content-config.json`, `copy-content.txt`, `logs/` và cache vẫn là local-only và bị Git ignore.

Các tool lớn phát triển độc lập có thể nằm dưới `tools/` nhưng không thuộc repository này. Ví dụ `tools/advance-clipboard/` tiếp tục là nested repository riêng và bị `multi-run-apps` ignore.
