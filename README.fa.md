<div dir="rtl" align="center">

# Cloud Swarm Hub — هاب تیم‌ورک ابری هوش مصنوعی‌ها

**[English](README.md)** | **فارسی**

سیستم هماهنگی ۲۴ ساعته و چندایجنتی (**Teamwork / Swarm**) برای کار هم‌زمان چند تب **Google Antigravity / Gemini** در کنار چند تب **Muse AI** (و **Claude / Cursor** از طریق MCP) روی یک VPS لینوکس سبک — **بدون لاگین اکانت شخصی روی سرور**، **بدون نیاز به دامنه**، با **خوابِ صفر-توکن** و **کدنویسی کامل توسط Muse**.

</div>

---

<div dir="rtl">

## معماری سیستم

</div>

```mermaid
flowchart TD
    User["کاربر (گوشی یا لپ‌تاپ)"] -->|"تونل SSH یا Tailscale"| Dash["داشبورد زنده دوزبانه (EN / FA)"]

    subgraph VPS["VPS لینوکس — یوزر قفل‌شده swarm (بدون شل و بدون root)"]
        SSH["دروازه قفل‌شده SSH ForcedCommand (swarm-gate)"]
        Core["هسته FastAPI + SQLite WAL + قفل فایل + Lease و Failover"]
        Git["چک سینتکس Git Worktree + Deploy Key تک‌ریپو"]
        MCP["اندپوینت Remote MCP (/mcp)"]
        Dash <--> Core
        SSH --> Core
        Core --> Git
        MCP <--> Core
    end

    GitHub["ریپازیتوری پروژه هدف در GitHub (برنچ‌های ایزوله + main تمیز)"]
    Git -->|"swarm/muse-*/bundle-*"| GitHub

    subgraph Panels["پنل‌های ابری هوش مصنوعی (چت‌های مستقل)"]
        AG["پنل وب Antigravity / Gemini (ag-1..N)<br/>Coordinator · کدنویس معماری · Verifier"]
        Muse["پنل وب Muse AI (muse-1..M)<br/>کدنویس کامل فیچر (Pull و Push تک‌مرحله‌ای)"]
        Other["Claude / Cursor / سایر کلاینت‌های MCP"]
    end

    AG <-->|"خواب صفر-توکن swarm_wait.py (اتصال مجدد بی‌صدا)"| SSH
    Muse <-->|"۱ دستور pull اسنپ‌شات ← کدنویسی و تست محلی ← ۱ دستور push"| SSH
    Other <-->|"JSON-RPC /mcp"| MCP
    AG <-->|"برنچ ایزوله و دروازه Merge توسط Verifier"| GitHub
```

<div dir="rtl">

## ویژگی‌های کلیدی

| قابلیت | نحوه عملکرد |
|---|---|
| **دروازه امن `Locked SSH-RPC`** | یوزر محدود `swarm` بدون پسورد، بدون `sudo` و بدون شل آزاد ساخته می‌شود. کلید SSH به `bin-swarm-gate` قفل شده و هر دستور دلخواه (مثل `ls /etc`) با کد `126 forbidden` رد می‌شود. |
| **خواب واقعی صفر-توکن** | اسکریپت `swarm_wait.py` داخل `/goal` انتی‌گرویتی در پس‌زمینه می‌خوابد؛ قطعی‌های لحظه‌ای شبکه/SSH را بی‌صدا وصل می‌کند و مدل را بیدار نمی‌کند (مصرف توکن در زمان انتظار: **صفر**). |
| **کدنویسی کامل توسط Muse AI** | دستور `muse_workspace.py pull` تسک‌های کدنویسی و کل اسنپ‌شات کدبیس را در **۱ مرحله** می‌گیرد. Muse داخل سندباکس خودش کد می‌زند و تست می‌گیرد (**۰ ریکوست آپلود**) و در پایان همه فایل‌ها را در **۱ دستور `push`** تحویل می‌دهد. |
| **تنظیم زنده تقسیم کدنویسی** | از بالای داشبورد با یک کلیک بین ۳ سیاست جابه‌جا شوید: **ذخیره سهمیه AG (بیشتر کدنویسی با Muse)**، **متوازن ۵۰/۵۰** یا **حداکثر سرعت (All-Hands)**. |
| **پکیج اسکیل استاندارد (`SKILL.md`)** | طراحی‌شده به سبک اسکیل‌های کلاد با لود مرحله‌ای (`Progressive Disclosure`)؛ آماده نصب برای **Antigravity**، **Gemini**، **Muse** و **Claude**. |
| **ضدتداخل و ضدقفل‌شدن ۲۴ ساعته** | قراردادهای موج صفر روی `main`، قفل مسیر فایل (`owned_paths`)، وضعیت زنده در SQLite (حذف کانفلیکت `HANDOFF.md`)، آزادسازی خودکار تسک‌های رهاشده (`Lease`)، تعویض نقش لحظه‌ای (`Swap Role`) و جایگزینی خودکار رهبر تیم (`Auto-Failover`). |

---

## راهنمای کامل راه‌اندازی و استفاده (قدم‌به‌قدم)

> **سریع‌ترین روش (راه‌اندازی ۱۰۰٪ خودکار با ۱ پرامپت):** اگر می‌خواهی خود هوش مصنوعی در ابتدای یک چت جدید به‌طور خودکار کل VPS را نصب، قفل امنیتی SSH را تست، لینک مخفی داشبورد را آماده و تیم Swarm را روشن کند، کافی است کلید SSH سرورت را پیوست کنی و پرامپت آماده [`prompts/00_auto_bootstrap_vps.md`](prompts/00_auto_bootstrap_vps.md) را بفرستی!

### قدم ۱ — نصب هسته مرکزی روی VPS لینوکس (۵ دقیقه — با رمز رندوم خودکار برای ایجنت‌ها)
روی هر VPS سبک دبیان یا اوبونتو (بدون GPU و بدون نیاز به دامنه/SSL) اجرا می‌شود. اسکریپت نصب به‌طور خودکار `SWARM_API_TOKEN`، لینک مخفی `SWARM_DASHBOARD_PATH` و یک رمز رندوم ۲۴ کاراکتری `SWARM_SSH_PASSWORD` **فقط برای یوزر قفل‌شده `swarm`** می‌سازد (در `/etc/ssh/sshd_config.d/99-swarm.conf` با `Match User swarm` و `ForceCommand` — یعنی لاگین `root`/ادمین همچنان فقط با کلید می‌ماند و ایجنت‌ها هیچ دسترسی شلی ندارند و دیگر نیازی به پیوست کردن کلید SSH در چت‌های بعدی نیست!):

</div>

```bash
git clone https://github.com/EHXAI/cloud-swarm-hub-v2.git
cd cloud-swarm-hub-v2
bash deploy/install_vps.sh --host 0.0.0.0 --port 80
```

<div dir="rtl">

مشاهده رمز رندوم، لینک داشبورد و توکن روی VPS و تست اتصال بدون کلید SSH:

</div>

```bash
sudo grep -E '^(SWARM_DASHBOARD_PATH|SWARM_API_TOKEN|SWARM_SSH_PASSWORD)=' /opt/swarm/.env

# تست اتصال با رمز رندوم (باید {"status": "ok", ...} برگرداند):
python3 skills/swarm-teamwork/scripts/swarm_client.py --ssh swarm@<VPS_IP> --password "<SWARM_SSH_PASSWORD>" ping
```

<div dir="rtl">

### قدم ۳ — وصل کردن ریپازیتوری پروژه هدف روی VPS (برای اسنپ‌شات کد و پوش خودکار بسته‌های Muse)
برای اینکه Muse موقع `pull` کل آخرین کدهای پروژه را ببیند و VPS بتواند برنچ‌های `swarm/muse-*/bundle-*` را **بدون لاگین کردن اکانت شخصی گیت‌هاب تو روی سرور** پوش کند، از یک **GitHub Deploy Key تک‌ریپو** استفاده می‌کنیم:

۱. ساخت کلید Deploy اختصاصی روی VPS:

</div>

```bash
sudo -u swarm ssh-keygen -t ed25519 -f /opt/swarm/.ssh/deploy_key -N "" -C "swarm-deploy-key"
sudo cat /opt/swarm/.ssh/deploy_key.pub
```

<div dir="rtl">

۲. در تنظیمات ریپازیتوری پروژه هدف در GitHub برو به `Settings → Deploy keys → Add deploy key`، کلید عمومی بالا را وارد کن و تیک **Allow write access** را بزن.

۳. کلون کردن ریپو در `/opt/swarm/repo` و فعال‌سازی آن در `/opt/swarm/.env`:

</div>

```bash
sudo -u swarm GIT_SSH_COMMAND="ssh -i /opt/swarm/.ssh/deploy_key -o StrictHostKeyChecking=accept-new" \
  git clone git@github.com:<OWNER>/<TARGET_REPO>.git /opt/swarm/repo

sudo tee -a /opt/swarm/.env >/dev/null <<'EOF'
SWARM_REPO_DIR=/opt/swarm/repo
SWARM_AUTO_PUSH=1
SWARM_GIT_SSH_COMMAND=ssh -i /opt/swarm/.ssh/deploy_key -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new
EOF

sudo systemctl restart swarm-hub.service
```

<div dir="rtl">

### قدم ۴ — باز کردن مستقیم داشبورد زنده (آی‌پی + کد رندوم مخفی، بدون نیاز به تونل)
دیگر نیازی به تونل SSH یا دامنه نیست! اسکریپت نصب به‌صورت خودکار یک کد رندوم امن (`SWARM_DASHBOARD_PATH`) می‌سازد و پنل را مستقیم روی پورت `80` (یا پورت انتخابی `--port`) بالا می‌آورد:
- هر کسی یا هر رباتی که `http://<VPS_IP>/`، `/docs`، `/static/*` یا `/health` را باز کند فقط **`404 Not Found`** می‌بیند.
- فقط آدرس مخفی تو پنل را باز می‌کند و داخل پنل هم برای اتصال به API و وب‌سوکت، `SWARM_API_TOKEN` لازم است (امنیت دولایه):

</div>

```bash
# دیدن کد رندوم لینک داشبورد و توکن روی VPS:
ssh <admin>@<VPS_IP> "sudo grep -E '^(SWARM_DASHBOARD_PATH|SWARM_API_TOKEN|SWARM_PORT)=' /opt/swarm/.env"
```

<div dir="rtl">

سپس مستقیم از مرورگر گوشی یا لپ‌تاپ این آدرس را باز کن:
`http://<VPS_IP>/<SWARM_DASHBOARD_PATH>`

در نوار بالای داشبورد می‌توانی هر لحظه زبان رابط کاربری را بین **فارسی** و **English** تغییر بدهی. *(هر وقت خواستی لینک را عوض کنی، مقدار `SWARM_DASHBOARD_PATH` را در `/opt/swarm/.env` تغییر بده و `sudo systemctl restart swarm-hub` را بزن.)*

### قدم ۵ — نصب اسکیل `swarm-teamwork` در پروژه هدف
یک‌بار این دستور را برای پروژه هدفت اجرا کن تا همه پلتفرم‌ها خودکار اسکیل را بشناسند:

</div>

```bash
python3 scripts/install_skills.py --target /path/to/your-target-project
```

<div dir="rtl">

مسیرهای نصب‌شده:
- `.agents/skills/swarm-teamwork/` ← برای **Google Antigravity** (وب و IDE)
- `.gemini/skills/swarm-teamwork/` ← برای **Gemini CLI / Gemini**
- `.muse/skills/swarm-teamwork/` + فایل یکپارچه `muse_web_custom_skill.md` ← برای **Muse AI** (محتوای این فایل را می‌توانی در Custom Skills پنل وب Muse ذخیره کنی)
- `.claude/skills/swarm-teamwork/` ← برای **Claude Code**

### قدم ۶ — روشن کردن تیم چندایجنتی در پنل‌های Antigravity و Muse
فایل کلید خصوصی (`id_ed25519`) را در هر چت پیوست کن و پرامپت انگلیسی آماده آن نقش را از پوشه [`prompts/`](prompts/README.md) کپی کن (پرامپت‌ها به زبان انگلیسی نوشته شده‌اند تا بالاترین دقت کدنویسی را روی همه مدل‌ها داشته باشند):

1. **تب اول Antigravity (`ag-1` — رهبر تیم / Coordinator):** [`prompts/01_antigravity_coordinator.md`](prompts/01_antigravity_coordinator.md)
2. **تب دوم و سوم Antigravity (`ag-2`, `ag-3` — کدنویس و بازرس):** [`prompts/02_antigravity_coder_verifier.md`](prompts/02_antigravity_coder_verifier.md)
3. **تب‌ها یا زمان‌بندهای Muse AI (`muse-1`, `muse-2` — کدنویس‌های کامل موازی):** [`prompts/03_muse_full_coder.md`](prompts/03_muse_full_coder.md)
4. **اتصال Claude / Cursor / هر ابزار MCP (اختیاری):** [`prompts/04_mcp_claude_cursor.md`](prompts/04_mcp_claude_cursor.md)

---

## اجرای داکر (جایگزین systemd)

</div>

```bash
cp .env.example .env
# مقدار SWARM_API_TOKEN را در .env تنظیم کنید
docker compose -f deploy/docker-compose.yml up -d --build
```

<div dir="rtl">

## اجرای تست‌های خودکار پروژه

</div>

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PYTHONPATH=. .venv/bin/pytest -v
```
