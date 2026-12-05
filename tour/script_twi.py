CHAPTERS = [
    {
        "id": "welcome", "title": "Akwaaba", "summary": "Nea app yi yɛ ne sɛnea ɛyɛ adwuma",
        "scenes": [
            {"id": "intro", "do": "landing_hero", "say": "Akwaaba ba MedPracticum Studio. Saa app yi sesa wo daa practicum nkrataa kɔ yɛ adwuma a wɔasiesie ne nsɛm a wɔde bɛkasa. Yɛbɛfa wo akwantu mu wɔ ɔkwan biara so, fi wo akontaabu bɔe ase."},
            {"id": "how", "do": "landing_steps", "say": "Ɛyɛ adwuma wɔ anammɔn ɛnan mu. Nea edi kan, bɔ wo attachment. Nea ɛto so abien, kyerɛw deɛ woyɛe da biara. Nea ɛto so abiɛsa, ma AI nkyerɛw wo report ne slides. Nea ɛto so anan, hwɛ, sesa na twe."},
            {"id": "install", "do": "landing_install", "say": "Wobɛtumi asan de app no agu wo fon so denam Install app button a ɛwɔ soro no so."}
        ]
    },
    {
        "id": "register", "title": "Bɔ wo akontaabu", "summary": "Nkyerɛw din wɔ simma bi mu",
        "scenes": [
            {"id": "open", "do": "go_register", "say": "Bere a worefi ase no, ka Get Started, na paw Create an account."},
            {"id": "identity", "do": "fill_register_identity", "say": "Kyerɛw wo din, username, email, index number, department ne level."},
            {"id": "security", "do": "fill_register_security", "say": "Fa wo phone number, na paw password a ɛyɛ den. Ka eye icon no so hwɛ deɛ woakyerɛw."},
            {"id": "referral", "do": "show_referral", "say": "Sɛ obi a ɔyɛ ambassador maa wo referral code a, kyerɛw ha. Sɛ wonni bi a, gyaw no mpan."},
            {"id": "submit", "do": "submit_register", "say": "Ka Register, na wo akontaabu no asiesie."}
        ]
    },
    {
        "id": "login", "title": "Kɔ mu", "summary": "San bra bere biara",
        "scenes": [
            {"id": "form", "do": "show_login", "say": "Sɛ wobɛsan aba a, fa wo username, email anaa phone number ne wo password kɔ mu."},
            {"id": "submit", "do": "submit_login", "say": "Ka Log in, na wobɛba wo dashboard so."}
        ]
    },
    {
        "id": "dashboard", "title": "Wo dashboard", "summary": "Hunu deɛ ɛwɔ app no mu",
        "scenes": [
            {"id": "overview", "do": "dash_overview", "say": "Ye dashboard. Wobɛhunu wo din, department ne level. Hwɛ notification bell no so na hwɛ nsɛm a ɛho hia. Cards no ka wo attachments ne logs."},
            {"id": "menu", "do": "dash_menu", "say": "Menu no fa wo kwan kɔ baabiara: attachments, daily logs, reports, presentations, workshops ne archive."},
            {"id": "empty", "do": "dash_no_attachment", "say": "Esiane sɛ wonni attachment no, dashboard no ka wo sɛ fi ase. Ma yɛnyɛ no seesei."}
        ]
    },
    {
        "id": "profile", "title": "Wo Profile", "summary": "Hwɛ wo akontaabu ne subscription",
        "scenes": [
            {"id": "open", "do": "profile_open", "say": "Ka wo mfoni a ɛwɔ soro nifa so no so na hwɛ wo akontaabu nsɛm."},
            {"id": "view", "do": "profile_view", "say": "Ɛha na wobɛhunu wo nsɛm nyinaa, sesa bi, na hwɛ sɛ wo subscription yɛ adwuma. Wobɛtumi asan afi mu wɔ ha."}
        ]
    },
    {
        "id": "attachment", "title": "Fi ase wɔ attachment", "summary": "Beae, nna ne competencies",
        "scenes": [
            {"id": "facility", "do": "att_facility", "say": "Bue Start or Add attachment na ka baabi a wokɔ. Paw wo beae no. Sɛ ɛnni hɔ a, kyerɛw din no."},
            {"id": "details", "do": "att_details", "say": "Kyerɛw academic year, start ne end dates, ne supervisor din. Fa report title, course code ne semester ka ho."},
            {"id": "competencies", "do": "att_competencies", "say": "Competency areas ho hia. Kyerɛw biara, ka microphone no so kasa, anaa twe mfoni."},
            {"id": "save", "do": "att_save", "say": "Ka Save attachment, na wo attachment no ayɛ adwuma."}
        ]
    },
    {
        "id": "logs", "title": "Daa logs", "summary": "Kyerɛw deɛ woyɛe da biara",
        "scenes": [
            {"id": "new", "do": "log_open", "say": "Bue New daily log. Paw da no ne unit a woyɛɛ adwuma no."},
            {"id": "fill", "do": "log_fill", "say": "Kyerɛw deɛ woyɛe, skills, ne challenges a wohyiae. Hwɛ, wo challenges bɛda adi wɔ wo report mu, na wo solutions bɛyɛ recommendations."},
            {"id": "save", "do": "log_save", "say": "Ka Save log entry. Sɛ wokyerɛw pii a, wo report bɛyɛ fɛ."},
            {"id": "view", "do": "log_list", "say": "View Logs kyerɛ biribiara. Wobɛtumi asesa anaa apow."}
        ]
    },
    {
        "id": "workshops", "title": "Workshops", "summary": "Kyerɛw nhyiam a wokɔ",
        "scenes": [
            {"id": "add", "do": "ws_add", "say": "Workshops yɛ baabi a wokyerɛw workshop biara a wokɔ. Paw da no, kyerɛw asɛm no, na ka Add Workshop."}
        ]
    },
    {
        "id": "report", "title": "Wo report", "summary": "AI kyerɛw, siesie ma twe",
        "scenes": [
            {"id": "preview", "do": "report_preview", "say": "Bue Reports. Wobɛhunu sɛnea report no bɛyɛ."},
            {"id": "settings", "do": "report_settings", "say": "Wobɛtumi de facility logo agu cover so. Hwɛ sɛ wo din nyinaa wɔ profile so."},
            {"id": "generate", "do": "report_generate", "say": "Sɛ wo subscription yɛ adwuma a, ka Generate Official Report. AI bɛkyerɛw chapters no nyinaa."}
        ]
    },
    {
        "id": "presentation", "title": "Wo presentation", "summary": "Slides a ɛwɔ notes",
        "scenes": [
            {"id": "templates", "do": "pptx_templates", "say": "Bue Presentations. Paw template biara, na preview no bɛkyerɛ sɛnea ɛbɛyɛ."},
            {"id": "build", "do": "pptx_build", "say": "Yɛ deck no ntɛm, anaa sesa font size ne slides no. Akyi no, wobɛtumi atwe PowerPoint no."}
        ]
    },
    {
        "id": "ai", "title": "AI ɔboafo", "summary": "Bisa biribiara fa wo practicum ho",
        "scenes": [
            {"id": "chat", "do": "ai_open", "say": "Wobɛhunu AI button no wɔ kokuro so. Twe no baabiara, na ka no so kasa. Ɔbɛtumi akenkan wo logs."},
            {"id": "attach", "do": "ai_attach", "say": "Ka paperclip no so de mfoni, PDF, anaa Word fa. Bisa no sɛ ɔnkyerɛw."}
        ]
    },
    {
        "id": "subscribe", "title": "Subscription", "summary": "Bue reports ne presentations",
        "scenes": [
            {"id": "plans", "do": "sub_plans", "say": "Nkyerɛw din ne logging yɛ free. Sɛ wopɛ sɛ woyɛ generate a, bue subscribe page na paw plan."},
            {"id": "pay", "do": "sub_pay", "say": "Fa sika kɔ mobile money so, kyerɛw reference, na ka notify button."}
        ]
    },
    {
        "id": "archive", "title": "Attachments ne archive", "summary": "Sesa, hwehwɛ, san fa",
        "scenes": [
            {"id": "attachments", "do": "all_attachments", "say": "All Attachments kyerɛ biribiara. Hwehwɛ beae, hwɛ logs, anaa bue Competency Area."},
            {"id": "archive", "do": "archive_view", "say": "Archive kyerɛ deɛ woapow. San fa no, anaa pow no koraa."}
        ]
    },
    {
        "id": "settings", "title": "App nhyehyɛe", "summary": "Kɔla, font ne app version",
        "scenes": [
            {"id": "open", "do": "settings_page", "say": "Bue Settings fi sidebar so na sesa app no sɛnea wopɛ. Wobɛtumi asesa hann ne sum ntɛm, na woahunu sɛnea font ne font size bɛyɛ. Ɛha nso na wobɛhunu app version a woreyɛ no ne cache nsɛm."}
        ]
    },
    {
        "id": "help", "title": "Ahoɔden", "summary": "Yɛwɔ ha ma wo",
        "scenes": [
            {"id": "contact", "do": "help_contact", "say": "Sɛ woanya ɔhaw bi a, ka phone icon no so. Yɛwɔ ha ma wo. Nyame nhyira wo wɔ practicum no mu."}
        ]
    }
]