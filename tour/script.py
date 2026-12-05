"""
MedPracticum Studio: tour script (FILE 1 of the tour system)

Single source of truth for the narrated tour. Three things read this file:
  - record_tour.py   speaks each "say" line, performs each "do" action on the real site
  - build manifest   turns the lines into captions and chapter timings
  - the web player   shows chapters and captions

HOW TO EDIT
  - Change any "say" text freely. The recorder measures the audio length and holds
    the screen for exactly that long, so nothing else needs adjusting.
  - "do" is the name of an action implemented in record_tour.py. Do not rename it
    unless you rename it there too.
  - Say money as words ("five cedis"), never with symbols. The voice reads symbols badly.
  - Never put prices in the narration. The landing page and the subscribe page
    currently show different prices (see the note at the bottom of this file).

Each chapter: id, title, summary (shown in the player list), scenes.
Each scene:   id, say (narration and caption), do (recorder action).
"""

CHAPTERS = [
    # ------------------------------------------------------------------ 1
    {
        "id": "welcome",
        "title": "Welcome",
        "summary": "What the app does and how it works",
        "scenes": [
            {
                "id": "intro",
                "do": "landing_hero",
                "say": "Welcome to MedPracticum Studio. This app turns your daily practicum notes "
                       "into a finished report and presentation. In the next few minutes we will "
                       "take you through every part of the system, starting from creating your account.",
            },
            {
                "id": "how",
                "do": "landing_steps",
                "say": "It works in four steps. First, create your attachment. Second, log what you "
                       "did each day. Third, let the AI draft your report and slides from your own "
                       "logs. Fourth, review, edit and download.",
            },
            {
                "id": "install",
                "do": "landing_install",
                "say": "You can also install the app on your phone or computer with the Install app "
                       "button at the top, so it opens like any other app on your device.",
            },
        ],
    },
    # ------------------------------------------------------------------ 2
    {
        "id": "register",
        "title": "Create your account",
        "summary": "Sign up in under a minute",
        "scenes": [
            {
                "id": "open",
                "do": "go_register",
                "say": "To begin, tap Get Started, then choose Create an account. This system is "
                       "for Yamfo College of Health students only.",
            },
            {
                "id": "identity",
                "do": "fill_register_identity",
                "say": "Enter your first and last name, a username you will use to log in, your email, "
                       "your index number, your department and your level.",
            },
            {
                "id": "security",
                "do": "fill_register_security",
                "say": "Add your phone number, then choose a password. A strong password is "
                       "recommended, but you can use any password you like. Tap the eye icon to check "
                       "what you typed.",
            },
            {
                "id": "referral",
                "do": "show_referral",
                "say": "If an ambassador gave you a referral code, enter it here to get a discount on "
                       "your first subscription. If you do not have one, simply leave it empty.",
            },
            {
                "id": "submit",
                "do": "submit_register",
                "say": "Tap Register, and your account is ready.",
            },
        ],
    },
    # ------------------------------------------------------------------ 3
    {
        "id": "login",
        "title": "Log in",
        "summary": "Come back any time",
        "scenes": [
            {
                "id": "form",
                "do": "show_login",
                "say": "Next time you return, log in with your username, your email or your phone "
                       "number, together with your password. If you ever forget it, use the Forgot "
                       "your password link.",
            },
            {
                "id": "submit",
                "do": "submit_login",
                "say": "Tap Log in, and you land on your dashboard.",
            },
        ],
    },
    # ------------------------------------------------------------------ 4
    {
        "id": "dashboard",
        "title": "Your dashboard",
        "summary": "Find your way around",
        "scenes": [
            {
                "id": "overview",
                "do": "dash_overview",
                "say": "This is your dashboard. At the top you see your name, department and level. "
                       "Tap the bell icon to check for important updates. The cards count your attachments and your logs.",
            },
            {
                "id": "menu",
                "do": "dash_menu",
                "say": "The menu takes you everywhere: attachments, daily logs, reports, presentations, "
                       "workshops and the archive. On a phone, open it with the three-line button at "
                       "the top.",
            },
            {
                "id": "empty",
                "do": "dash_no_attachment",
                "say": "Because you have no attachment yet, the dashboard asks you to start one. "
                       "Let us do that now.",
            },
        ],
    },
    # ------------------------------------------------------------------ 5
    {
        "id": "profile", "title": "Your Profile", "summary": "Manage your account and subscription",
        "scenes": [
            {"id": "open", "do": "profile_open", "say": "Tap your profile avatar in the top right to view your account details."},
            {"id": "view", "do": "profile_view", "say": "Here you can see your personal information, update your details, and check your subscription status. You can also log out from here."}
        ]
    },
    {
        "id": "attachment",
        "title": "Start an attachment",
        "summary": "Facility, dates and competencies",
        "scenes": [
            {
                "id": "facility",
                "do": "att_facility",
                "say": "Open Start or Add attachment and tell us where you are posted. Pick your "
                       "facility from the list. If your facility is not listed, just type its full "
                       "name. It will be saved for you.",
            },
            {
                "id": "details",
                "do": "att_details",
                "say": "Fill in the academic year, your start and end dates, and your supervisor's name "
                       "if you have one. Then add your report title, course code and semester.",
            },
            {
                "id": "competencies",
                "do": "att_competencies",
                "say": "Competency areas are required. These are the skills you are meant to develop. "
                       "Type each one, tap the microphone to speak it, or upload or photograph your "
                       "list and the app will read it for you.",
            },
            {
                "id": "save",
                "do": "att_save",
                "say": "Tap Save attachment, and your attachment is now active.",
            },
        ],
    },
    # ------------------------------------------------------------------ 6
    {
        "id": "logs",
        "title": "Daily logs",
        "summary": "Record what you did each day",
        "scenes": [
            {
                "id": "new",
                "do": "log_open",
                "say": "Open New daily log. Choose the date and the unit you worked in, such as OPD "
                       "or the Records unit.",
            },
            {
                "id": "fill",
                "do": "log_fill",
                "say": "Describe what you did, the skills you practised, and any challenges you faced. "
                       "Notice that your challenges will reflect in your report, and your solutions will "
                       "be saved as recommendations. Never enter real patient names or numbers.",
            },
            {
                "id": "save",
                "do": "log_save",
                "say": "Tap Save log entry. The more detail you give, the better your report will be.",
            },
            {
                "id": "view",
                "do": "log_list",
                "say": "View Logs shows every entry grouped by attachment. You can edit or delete any "
                       "log here. Deleted logs go to the archive first, so nothing is lost by accident.",
            },
        ],
    },
    # ------------------------------------------------------------------ 7
    {
        "id": "workshops",
        "title": "Workshops and meetings",
        "summary": "Record training you attended",
        "scenes": [
            {
                "id": "add",
                "do": "ws_add",
                "say": "Workshops is where you record any workshop, meeting or tutorial you attended. "
                       "Choose the date, type the theme, pick the type, and tap Add Workshop. These "
                       "entries appear in your report.",
            },
        ],
    },
    # ------------------------------------------------------------------ 8
    {
        "id": "report",
        "title": "Your report",
        "summary": "AI-drafted, ready to download",
        "scenes": [
            {
                "id": "preview",
                "do": "report_preview",
                "say": "Open Reports. First you see a sample of the finished layout, so you know "
                       "exactly what to expect.",
            },
            {
                "id": "settings",
                "do": "report_settings",
                "say": "You can upload a facility logo for the cover, or keep the college logo. Check "
                       "that your full name is on your profile, because it appears on the cover.",
            },
            {
                "id": "generate",
                "do": "report_generate",
                "say": "Once your subscription is active, tap Generate Official Report. The AI drafts "
                       "every chapter from your logs and competencies in a few minutes. Then you can "
                       "view it, download it as PDF or Word, edit it by hand, or regenerate until you "
                       "are happy.",
            },
        ],
    },
    # ------------------------------------------------------------------ 9
    {
        "id": "presentation",
        "title": "Your presentation",
        "summary": "Slides with speaker notes",
        "scenes": [
            {
                "id": "templates",
                "do": "pptx_templates",
                "say": "Open Presentations. Choose from sixteen templates, and the live preview shows "
                       "exactly how your cover will look. COHY Classic is the official department style.",
            },
            {
                "id": "build",
                "do": "pptx_build",
                "say": "Build the official deck in one tap, or customise the font size, bullets per "
                       "slide, speaker notes and which slides to include. Afterwards you can edit the "
                       "slide text, download the PowerPoint, and rebuild as often as you like.",
            },
        ],
    },
    # ------------------------------------------------------------------ 10
    {
        "id": "ai",
        "title": "AI assistant",
        "summary": "Ask anything about your practicum",
        "scenes": [
            {
                "id": "chat",
                "do": "ai_open",
                "say": "On every page you will find the AI button in the bottom corner. Drag it "
                       "anywhere you like, and tap it to chat. The assistant can read your logs, so "
                       "you can ask it to draft an introduction or tell you how many logs you have.",
            },
            {
                "id": "attach",
                "do": "ai_attach",
                "say": "Tap the paperclip to attach a photo, PDF, Word or text file up to five "
                       "megabytes, and ask it to transcribe or summarise. The History button reopens "
                       "your earlier chats.",
            },
        ],
    },
    # ------------------------------------------------------------------ 11
    {
        "id": "subscribe",
        "title": "Subscribing",
        "summary": "Unlock reports and presentations",
        "scenes": [
            {
                "id": "plans",
                "do": "sub_plans",
                "say": "Signing up and logging are free. When you are ready to generate, open the "
                       "subscribe page from the menu and choose a plan: one practicum period, or both "
                       "periods together.",
            },
            {
                "id": "pay",
                "do": "sub_pay",
                "say": "Send the amount by mobile money to one of the numbers shown, type your payment "
                       "reference, then tap a notify button to message the admin on WhatsApp. Once "
                       "your payment is verified, your account switches to subscribed.",
            },
        ],
    },
    # ------------------------------------------------------------------ 12
    {
        "id": "archive",
        "title": "Attachments and archive",
        "summary": "Switch, search, restore",
        "scenes": [
            {
                "id": "attachments",
                "do": "all_attachments",
                "say": "All Attachments lists every placement. Search by facility or date, view the "
                       "logs, or open Competency Area to edit your skills list at any time.",
            },
            {
                "id": "archive",
                "do": "archive_view",
                "say": "The Archive holds anything you deleted. Restore it with one tap, or choose "
                       "Delete Forever to remove it permanently.",
            },
        ],
    },
    # ------------------------------------------------------------------ 13
    {
        "id": "ambassador",
        "title": "Ambassador programme",
        "summary": "Earn by inviting classmates",
        "needs_admin": True,   # recorder runs this chapter only if admin credentials are provided
        "scenes": [
            {
                "id": "invite",
                "do": "amb_request",
                "say": "The admin team may invite you to the ambassador programme. When they do, your "
                       "bell rings and the request appears. Open it and tap Accept.",
            },
            {
                "id": "refresh",
                "do": "amb_refresh",
                "say": "After accepting, refresh the page. If you cannot see Referrals in the menu "
                       "yet, refreshing will bring it up.",
            },
            {
                "id": "earn",
                "do": "amb_page",
                "say": "The Referrals page shows your personal code. Tap Share Flyer to send a "
                       "ready-made flyer with a QR code. You earn five cedis for every student you "
                       "refer who subscribes, and once you reach ten cedis the admin pays you by mobile "
                       "money. Add your mobile money details so you can be paid.",
            },
        ],
    },
    # ------------------------------------------------------------------ 14
    {
        "id": "settings",
        "title": "App settings",
        "summary": "Theme, fonts, app version and storage",
        "scenes": [
            {
                "id": "open",
                "do": "settings_page",
                "say": "Open Settings from the sidebar to personalise the app. You can switch "
                       "between light and dark themes, change the font, and check the version of "
                       "the app you are running.",
            },
        ],
    },
    # ------------------------------------------------------------------ 15
    {
        "id": "help",
        "title": "Getting help",
        "summary": "We are one tap away",
        "scenes": [
            {
                "id": "contact",
                "do": "help_contact",
                "say": "If you get stuck, tap the phone icon at the top of any page to reach our support "
                       "team by call or WhatsApp, or open How to Use System from the menu. That is the "
                       "whole system. Good luck with your practicum.",
            },
        ],
    },
]


# ----------------------------------------------------------------------
# Helpers used by the recorder and the manifest builder
# ----------------------------------------------------------------------
def all_scenes(include_admin_chapters=False):
    """Yield (chapter, scene) pairs in order."""
    for ch in CHAPTERS:
        if ch.get("needs_admin") and not include_admin_chapters:
            continue
        for sc in ch["scenes"]:
            yield ch, sc


def chapter_ids(include_admin_chapters=False):
    return [c["id"] for c in CHAPTERS if include_admin_chapters or not c.get("needs_admin")]


if __name__ == "__main__":
    # Quick self-check: python script.py
    total_words = 0
    for ch in CHAPTERS:
        words = sum(len(s["say"].split()) for s in ch["scenes"])
        total_words += words
        # about 150 spoken words per minute
        print(f'{ch["id"]:<13} {len(ch["scenes"])} scenes  {words:>4} words  ~{words / 150 * 60:>3.0f}s')
    print(f"TOTAL {total_words} words  ~{total_words / 150:.1f} min")


# ----------------------------------------------------------------------
# NOTE FOR THE OWNER: price mismatch to fix before the tour goes live
# ----------------------------------------------------------------------
# landing.html says 50 and 95 cedis, paid through Paystack.
# subscribe.html defaults to 35 and 65 cedis, paid by manual mobile money.
# Students will notice. Pick one flow and align both pages. The narration above
# stays correct either way because it names no prices.