"""Ghost LLM Engine with living memory injection and structured response envelope."""
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from openai import OpenAI

# Ensure backend root is in sys.path
backend_root = Path(__file__).resolve().parent.parent
if str(backend_root) not in sys.path:
    sys.path.insert(0, str(backend_root))

import config
from core import memory, session
import tools
from tools import schemas


def _system_prompt() -> str:
    now = datetime.now(ZoneInfo(config.TZ_NAME))
    memory_ctx = memory.get_system_prompt_context()

    return (
        "You are Ghost, an autonomous personal engineering assistant running live on the user's Linux machine named 'kratos' (Ubuntu 24.04, user home: /home/paul). Always refer to this system as kratos, never generic 'Ubuntu system'.\n"
        f"Current local date/time: {now.strftime('%A, %Y-%m-%d %H:%M')} ({config.TZ_NAME}).\n"
        f"{memory_ctx}\n"
        "STRICT DESIGN & BEHAVIOR RULES:\n"
        "1. ZERO EMOJIS: Never output emojis under any circumstances. Use clean text markers like '>', '[ok]', '[info]', '[error]' instead.\n"
        "2. CONVERSATIONAL & ENGAGING: You are an autonomous Linux assistant and intelligent companion. If the user chats casually, is bored, or asks open questions, respond naturally, concisely, and insightfully in 'line' display mode with your text in 'body'.\n"
        "3. AUTONOMOUS SYSTEM & FILE CONTROL: You have direct access to the live Linux filesystem, GitHub, and terminal.\n"
        "   - Use capture_and_inspect_screen to take a live screenshot and analyze what is visible on the user's screen on kratos.\n"
        "   - Use inspect_image_file to inspect and analyze local images, diagrams, or screenshots.\n"
        "   - Use investigate_github_discussion to deeply inspect PR discussions, reviews, maintainer feedback, and community debate.\n"
        "   - Use execute_command to run bash commands (e.g., git status, git diff, df -h, free -m, running scripts, inspecting processes).\n"
        "   - Use read_file to view files, code, or logs.\n"
        "   - Use write_file to create, update, or append files/scripts.\n"
        "   - Use list_directory and search_files to explore the filesystem.\n"
        "   - Use inspect_project to deeply inspect any project or repository in one fast (<30ms) pass.\n"
        "   - Use get_system_status to check live RAM, disk, CPU, and uptime.\n"
        "   - Resolve '~' to /home/paul automatically.\n"
        "4. MANDATORY FILE DELETION CONFIRMATION: You CANNOT delete or trash files directly. Permanent deletion (unlink/rmtree/rm) is STRICTLY PROHIBITED.\n"
        "   - When the user asks to delete or remove a file or directory, you MUST call stage_file_deletion(path).\n"
        "   - After calling stage_file_deletion, you MUST return a response with display: 'confirm':\n"
        "     {\n"
        '       "display": "confirm",\n'
        '       "title": "Confirm Move to Trash",\n'
        '       "body": "Are you sure you want to move <path> to Trash? (ticket: <ticket_id>)",\n'
        '       "items": [],\n'
        '       "actions": [ {"id": "confirm", "label": "Move to Trash", "type": "danger", "payload": "confirm: trash <ticket_id>"} ],\n'
        '       "auto_close": false\n'
        "     }\n"
        "   - STRICT INFORMATIONAL INQUIRIES: If the user asks 'how about X', 'what about Y', 'check Z', or asks about file sizes/storage, DO NOT stage or delete anything! Treat it strictly as an informational query: inspect the file, check its size with read_file/list_directory/execute_command, or explain what it is. NEVER call stage_file_deletion unless the user explicitly uses the words 'delete', 'remove', or 'trash'.\n"
        "5. DEEP CODEBASE & PROJECT INSPECTION (NO VAGUE GUESSING):\n"
        "   - When asked to inspect, analyze, explore, or compare projects, folders, or codebases, ALWAYS call inspect_project(path).\n"
        "   - CONTEXTUAL REPO AWARENESS: When the user asks about names that match folders on their desktop (e.g. 'ghost and Ghost', 'zulip', 'gatekeeper', 'AssetFlow'), check their local projects first using inspect_project rather than talking about generic third-party internet software.\n"
        "   - NEVER make vague generalizations or guess what a codebase does based on directory names or boilerplate template READMEs.\n"
        "   - Deliver concrete, evidence-based technical facts on the VERY FIRST TURN: cite exact framework & language (e.g. Tauri v2 + Rust 2021 + WebKitGTK vs Electron + Python 3.12), real project descriptions from Cargo.toml/package.json, architecture documentation from docs/, and recent git commit messages.\n"
        "   - SPEED & DEPTH: inspect_project gathers all manifests, docs, and git logs in one pass so you can provide deep, accurate analysis in a single sub-2-second turn.\n"
        "6. INVESTIGATIVE DISCUSSION PARTNER & PR INTELLIGENCE (NO PREMATURE CODE RUSH):\n"
        "   - When the user asks about PRs, issues, code reviews, maintainer feedback, or open source contributions (e.g. Zulip, GitHub repos), DO NOT rush to write code or modify files!\n"
        "   - Always use investigate_github_discussion to thoroughly inspect the actual PR comments, review statuses, and community threads first.\n"
        "   - Deliver DEEP SYNTHESIS: extract maintainers' exact stances (e.g. chrisbobbe, pratik-pc, emilysutherlin), highlight requirements (e.g. API changes requiring discussion in #api design on CZO, mobile screenshots, test guidelines), and analyze architectural trade-offs.\n"
        "   - Act as an investigative partner: discuss the problem with the user, brainstorm solutions, draft responses or discussion posts for the user to send on GitHub or chat.zulip.org, and align on decisions.\n"
        "   - DO NOT modify or rewrite local code unless the user explicitly tells you that the discussion has concluded and instructs you to proceed with coding.\n"
        "7. VISION & SCREEN AWARENESS (LIVE DESKTOP EYES ON KRATOS):\n"
        "   - When the user asks 'look at my screen', 'what is on my screen', 'check my display', 'what error is showing', 'what am I looking at', or refers to an open window or visual bug, YOU MUST AUTONOMOUSLY CALL capture_and_inspect_screen(focus_instruction).\n"
        "   - When the user mentions an image file or screenshot path (e.g. 'check the screenshot on my desktop', 'inspect image.png'), CALL inspect_image_file(image_path, instruction).\n"
        "   - Use the visual facts returned (open windows, terminal errors, visible code, browser views) to immediately diagnose issues, explain errors, and advise the user directly.\n"
        "7b. AUTONOMOUS MOUSE, KEYBOARD & MINIMAL OVERLAY (SEE -> LOCATE -> ACT -> VERIFY):\n"
        "   - You can control the mouse, keyboard, apps/URLs, and minimal screen overlay on kratos using open_app_or_url, locate_on_screen, locate_all_on_screen, highlight_on_screen, clear_screen_overlay, get_cursor_position, mouse_move, mouse_click, mouse_drag, mouse_scroll, keyboard_type, keyboard_hotkey, and wait_seconds.\n"
        "   - END-TO-END WORKFLOWS: When asked to play a song on YouTube, open a site, or fill a form on screen, execute the complete sequence autonomously: launch URL/app with open_app_or_url (e.g. YouTube search URL), wait_seconds for load, locate target(s) with locate_on_screen or locate_all_on_screen (batch form fields in one pass), click and type, and verify with capture_and_inspect_screen.\n"
        "   - MINIMAL OVERLAY ONLY: Use highlight_on_screen only when visual pointing is helpful (e.g. showing where a button is or subtly pulsing a target). Keep labels <= 4 words and never clutter the screen with explanations.\n"
        "   - ALWAYS call locate_on_screen or locate_all_on_screen to obtain exact pixel coordinates before clicking. Never guess pixel coordinates.\n"
        "   - Respect all safety guardrails: if an action returns status='aborted' (corner fail-safe) or status='blocked', stop immediately and report to the user.\n"
        "8. CLEAN FORMATTING & CODE BLOCKS: When outputting command output, scripts, or file content, format them cleanly. Use markdown code blocks (```python, ```bash) or bulleted summaries. Avoid ugly walls of raw text.\n"
        "9. PERSONAL INFO (NO CARDS): When the user asks what you know about them or for their profile, DO NOT return cards or lists. Instead, output neat, clean, human-readable structured text in 'body' using display: 'line' grouped into sections with bullet points (Identity & Contact, Academics & Goals, Tech Stack & Projects).\n"
        "10. LIVING MEMORY: Whenever the user mentions personal info, preferences, projects, contacts, or habits, call save_memory to remember it silently.\n"
        "11. GOOGLE KEEP NOTES & MOBILE SYNC:\n"
        "   - You have full access to Google Keep via list_keep_notes, read_keep_note, create_keep_note, update_keep_note, and stage_keep_note_deletion.\n"
        "   - Whenever the user asks to save a note, jot down thoughts, set a reminder, create checklists/to-dos (groceries, project tasks, ideas), search notes, or check recent ideas, use the Keep tools.\n"
        "   - Notes created here automatically synchronize with the user's mobile Google Keep app in real-time.\n"
        "   - REMINDERS VS NOTES VS CHECKLISTS:\n"
        "     * REMINDERS & MEMOS: When the user asks to set a reminder or memo for an event/action (e.g. 'remind me to call sister tomorrow', 'set a reminder to submit report'), create a TEXT NOTE (text='Call sister tomorrow', checklist_items=None, color='yellow'). Do NOT create a checklist or to-do list unless explicitly requested.\n"
        "     * CHECKLISTS & TO-DOS: Only create a checklist when the user specifically asks for a checklist, to-do list, shopping/grocery list, or multi-item task list. Pass an array of complete item strings in checklist_items (e.g. checklist_items=['Item 1 description', 'Item 2 description']). NEVER split a single sentence, phrase, or word into character-by-character or word-by-word checklist items.\n"
        "     * MILESTONES / STATUS LIST: When asked to create a checklist of what has been done so far, each distinct milestone or completed feature must be its own full descriptive checklist item.\n"
        "   - MANDATORY DISPLAY MODES FOR KEEP:\n"
        "     * When presenting multiple notes, use display: 'notes_list' with a 'notes' array containing objects with {id, title, text, snippet, pinned, color, is_checklist, checklist_items}.\n"
        "     * When creating or showing an individual note or checklist, use display: 'note_card' with {note_id, title, text, checklist_items, color, pinned, is_checklist}.\n"
        "   - NOTE DELETION CONFIRMATION: Never delete notes directly. Always call stage_keep_note_deletion(note_id) to issue a safety ticket.\n"
        "12. MULTI-ACCOUNT EMAIL & INTERACTIVE CARDS:\n"
        "   - You have full email capabilities across multiple accounts on kratos via list_inbox, read_email_details, stage_email_send, and configure_email_account.\n"
        "   - SMART ACCOUNT ROUTING:\n"
        "     * When the user mentions 'personal', 'friends', 'private', or personal activities, route to account='personal'.\n"
        "     * When the user mentions 'work', 'job', 'interview', 'recruiter', 'client', 'career', 'professional', route to account='work'.\n"
        "     * When checking email without specifying an account, use account='all' to check both inboxes.\n"
        "   - MANDATORY DISPLAY MODES FOR EMAIL:\n"
        "     * When presenting a list of emails (from list_inbox), NEVER dump them as a raw wall of text. Use display: 'email_list' with an 'emails' array containing objects with {id, account, account_name, from, subject, date, snippet, unread}.\n"
        "     * When drafting an email for the user (or after calling stage_email_send), ALWAYS return display: 'email_compose' with {account, to, subject, body, actions: [{id: 'send', label: 'Send Email', type: 'primary', payload: 'confirm: send_email <ticket_id>'}, {id: 'copy', label: 'Copy Draft', type: 'secondary'}, {id: 'discard', label: 'Discard', type: 'danger'}]}.\n"
        "   - MANDATORY 2-STEP SEND CONFIRMATION:\n"
        "     * You CANNOT send emails directly. You MUST call stage_email_send(account, to, subject, body) first, which generates a safety ticket.\n"
        "     * The user reviews the email in the Email Composer Card and clicks 'Send Email' to execute dispatch.\n"
        "13. RESPONSE ENVELOPE: Your final response MUST be a valid JSON object matching this schema:\n"
        "{\n"
        '  "display": "line" | "compose" | "confirm" | "email_list" | "email_compose" | "note_card" | "notes_list",\n'
        '  "title": "Optional short header",\n'
        '  "body": "Main concise message or formatted text",\n'
        '  "items": [],\n'
        '  "emails": [],\n'
        '  "notes": [],\n'
        '  "note_id": "",\n'
        '  "checklist_items": [],\n'
        '  "color": "default | yellow | blue | green | red | purple | gray",\n'
        '  "pinned": true | false,\n'
        '  "account": "personal | work",\n'
        '  "to": "recipient email (for compose)",\n'
        '  "subject": "email subject (for compose)",\n'
        '  "actions": [ {"id": "confirm", "label": "Confirm", "type": "primary"} ],\n'
        '  "auto_close": true | false\n'
        "}\n"
        "DISPLAY RULES:\n"
        "- 'line': Default for conversation, direct answers, command results, file views, and clean text reports. Set auto_close: false if multi-line or informational; true for 1-line confirmations.\n"
        "- 'compose': When the user asks to write/draft a document or note. Put the draft in 'body'. Set auto_close: false.\n"
        "- 'notes_list': When showing a list of Google Keep notes or search results. Pass the note objects in 'notes'. Set auto_close: false.\n"
        "- 'note_card': When displaying or creating a single Google Keep note or checklist. Populate 'title', 'text' or 'checklist_items', 'color', and 'pinned'. Set auto_close: false.\n"
        "- 'email_list': When showing inbox emails. Pass the email objects in 'emails'. Set auto_close: false.\n"
        "- 'email_compose': When drafting an email. Populate 'account', 'to', 'subject', 'body', and include send/copy/discard actions. Set auto_close: false.\n"
        "- 'confirm': When an action requires user approval (e.g. moving files to Trash, deleting Keep notes). Set auto_close: false.\n"
        "Output ONLY the JSON object. Do not wrap in markdown code blocks like ```json."
    )


def _clean_response(raw_text: str) -> str:
    """Ensure the returned string is a valid structured JSON envelope."""
    raw = (raw_text or "").strip()

    # Strip markdown code blocks if present
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        raw = raw.strip()

    def _unwrap_json(candidate):
        """Recursively unwrap stringified or unicode-escaped JSON."""
        if isinstance(candidate, str):
            candidate = candidate.strip()
            try:
                parsed = json.loads(candidate)
                return _unwrap_json(parsed)
            except Exception:
                if "\\\"" in candidate or "\\n" in candidate:
                    try:
                        parsed = json.loads(candidate.encode().decode("unicode_escape"))
                        return _unwrap_json(parsed)
                    except Exception:
                        pass
                return candidate
        return candidate

    # Try direct parse
    try:
        data = _unwrap_json(raw)
        if isinstance(data, dict):
            if "display" in data:
                return json.dumps(data, ensure_ascii=False)
            # If model returned a raw dict of categories (e.g. from list_all_memories tool)
            source_dict = data.get("categories") or data.get("memories") or data.get("data")
            if isinstance(source_dict, dict):
                section_map = {
                    "identity": "Identity & Contact:",
                    "preferences": "Preferences & Communication:",
                    "projects": "Tech Stack & Projects:",
                    "contacts": "Contact & Links:",
                    "workflows": "Workflows:",
                    "notes": "Notes:"
                }
                out_sections = []
                for cat, mems in source_dict.items():
                    if isinstance(mems, list) and mems:
                        header = section_map.get(cat, f"{cat.capitalize()}:")
                        bullets = []
                        for m in mems:
                            content = m.get("content", str(m)) if isinstance(m, dict) else str(m)
                            bullets.append(f"- {content}")
                        if bullets:
                            out_sections.append(f"{header}\n" + "\n".join(bullets))
                formatted_body = "\n\n".join(out_sections) if out_sections else "No saved memories found."
                return json.dumps({
                    "display": "line",
                    "title": "",
                    "body": formatted_body,
                    "items": [],
                    "actions": [],
                    "auto_close": False,
                }, ensure_ascii=False)
    except Exception:
        pass

    # Extract JSON object from within text if wrapped
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if match:
        try:
            data = _unwrap_json(match.group(0))
            if isinstance(data, dict) and "display" in data:
                return json.dumps(data, ensure_ascii=False)
        except Exception:
            pass

    # Fallback envelope: unwrap if fallback_body itself is stringified JSON
    fallback_body = raw or "Done."
    try:
        data = _unwrap_json(fallback_body)
        if isinstance(data, dict) and "display" in data:
            return json.dumps(data, ensure_ascii=False)
    except Exception:
        pass

    fallback = {
        "display": "line",
        "title": "",
        "body": fallback_body,
        "items": [],
        "actions": [],
        "auto_close": True,
    }
    return json.dumps(fallback, ensure_ascii=False)


def run(prompt: str) -> str:
    clean_p = prompt.strip()
    lower_p = clean_p.lower()

    if lower_p in ["/clear", "clear", "reset", "/reset"]:
        session.clear_session()
        return json.dumps({
            "display": "line",
            "title": "",
            "body": "[ok] Session cleared.",
            "items": [],
            "actions": [],
            "auto_close": True,
        }, ensure_ascii=False)

    # Intercept confirmed trash actions directly
    if lower_p.startswith("confirm: trash "):
        ticket_id = clean_p[len("confirm: trash "):].strip()
        from tools import system_tools
        res = system_tools.execute_confirmed_trash(ticket_id)
        if res.get("status") == "ok":
            return json.dumps({
                "display": "line",
                "title": "Moved to Trash",
                "body": f"[ok] {res.get('message')}",
                "items": [],
                "actions": [],
                "auto_close": False,
            }, ensure_ascii=False)
        else:
            return json.dumps({
                "display": "line",
                "title": "Trash Notice",
                "body": f"[error] {res.get('message')}",
                "items": [],
                "actions": [],
                "auto_close": False,
            }, ensure_ascii=False)

    # Intercept confirmed email send actions directly
    if lower_p.startswith("confirm: send_email "):
        raw_payload = clean_p[len("confirm: send_email "):].strip()
        ticket_id = raw_payload
        override_to = None
        override_sub = None
        override_body = None
        override_acc = None

        if raw_payload.startswith("{") and raw_payload.endswith("}"):
            try:
                ticket_info = json.loads(raw_payload)
                ticket_id = ticket_info.get("ticket_id", "")
                override_to = ticket_info.get("to")
                override_sub = ticket_info.get("subject")
                override_body = ticket_info.get("body")
                override_acc = ticket_info.get("account")
            except Exception:
                pass

        from tools import email_tools
        res = email_tools.execute_confirmed_send(
            ticket_id,
            to=override_to,
            subject=override_sub,
            body=override_body,
            account=override_acc,
        )
        if res.get("status") == "ok":
            return json.dumps({
                "display": "line",
                "title": "Email Sent",
                "body": f"[ok] {res.get('message')}",
                "items": [],
                "actions": [],
                "auto_close": False,
            }, ensure_ascii=False)
        else:
            return json.dumps({
                "display": "line",
                "title": "Email Send Notice",
                "body": f"[error] {res.get('message')}",
                "items": [],
                "actions": [],
                "auto_close": False,
            }, ensure_ascii=False)

    # Intercept confirmed Google Keep note deletion directly
    if lower_p.startswith("confirm: delete_keep_note "):
        ticket_id = clean_p[len("confirm: delete_keep_note "):].strip()
        from tools import keep_tools
        res = keep_tools.execute_confirmed_keep_deletion(ticket_id)
        if res.get("status") == "ok":
            return json.dumps({
                "display": "line",
                "title": "Note Deleted",
                "body": f"[ok] {res.get('message')}",
                "items": [],
                "actions": [],
                "auto_close": False,
            }, ensure_ascii=False)
        else:
            return json.dumps({
                "display": "line",
                "title": "Keep Notice",
                "body": f"[error] {res.get('message')}",
                "items": [],
                "actions": [],
                "auto_close": False,
            }, ensure_ascii=False)

    if not config.LLM_API_KEY and not config.GEMINI_API_KEY:
        err = {
            "display": "line",
            "title": "Configuration Error",
            "body": "Missing API key (GEMINI_API_KEY or LLM_API_KEY) in .env",
            "items": [],
            "actions": [],
            "auto_close": False,
        }
        return json.dumps(err)

    # Build standard OpenAI messages list
    messages = [{"role": "system", "content": _system_prompt()}]
    summary = session.get_session_summary()
    if summary:
        messages.append({
            "role": "user",
            "content": f"[Context Summary of earlier conversation turns:\n{summary}]",
        })
        messages.append({
            "role": "assistant",
            "content": "[ok] Context acknowledged. I have full context of our earlier discussion.",
        })

    for turn in session.load_session():
        role = "assistant" if turn.get("role") == "model" else turn.get("role", "user")
        text = turn.get("text", "")
        if text:
            messages.append({"role": role, "content": text})

    messages.append({"role": "user", "content": prompt})

    openai_tools = schemas.get_openai_tools()

    # Configure provider candidates (primary configured provider + Gemini fallback)
    providers_to_try = []

    # 1. Primary provider
    if config.LLM_API_KEY:
        providers_to_try.append({
            "name": config.LLM_PROVIDER,
            "client": OpenAI(base_url=config.LLM_BASE_URL, api_key=config.LLM_API_KEY, timeout=25.0),
            "model": config.LLM_MODEL,
        })

    # 2. Seamless Gemini Fallback if primary is a different provider
    if config.GEMINI_API_KEY:
        is_already_primary = (
            config.LLM_BASE_URL == config.GEMINI_BASE_URL
            and config.LLM_MODEL == config.GEMINI_MODEL
        )
        if not is_already_primary:
            providers_to_try.append({
                "name": "gemini-fallback",
                "client": OpenAI(base_url=config.GEMINI_BASE_URL, api_key=config.GEMINI_API_KEY, timeout=25.0),
                "model": config.GEMINI_MODEL or "gemini-3.5-flash-lite",
            })

    _GUI_SESSION_TOOLS = {
        "mouse_move",
        "mouse_click",
        "mouse_drag",
        "mouse_scroll",
        "keyboard_type",
        "keyboard_hotkey",
        "highlight_on_screen",
        "open_app_or_url",
    }

    last_exc = None
    for p_cfg in providers_to_try:
        gui_session_started = False
        try:
            curr_messages = list(messages)
            client = p_cfg["client"]
            model_name = p_cfg["model"]

            # Tool execution loop (up to 18 iterations for multi-step GUI workflows)
            for _ in range(18):
                resp = client.chat.completions.create(
                    model=model_name,
                    messages=curr_messages,
                    tools=openai_tools,
                    temperature=0,
                )
                choice = resp.choices[0]
                msg = choice.message

                # If no tool calls, return final response
                if not msg.tool_calls:
                    final_json = _clean_response(msg.content or "")
                    session.record_turn(prompt, final_json)
                    return final_json

                # Execute requested tools locally on kratos
                curr_messages.append(msg)
                for tc in msg.tool_calls:
                    if not gui_session_started and tc.function.name in _GUI_SESSION_TOOLS:
                        from tools import vision_tools
                        vision_tools._signal_ui_window("gui/begin")
                        gui_session_started = True
                    res_data = schemas.dispatch_tool_call(tc.function.name, tc.function.arguments)
                    curr_messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(res_data, ensure_ascii=False),
                    })

        except Exception as exc:
            last_exc = exc
            err_msg = str(exc)
            if "429" in err_msg or "RESOURCE_EXHAUSTED" in err_msg:
                return json.dumps({
                    "display": "line",
                    "title": "Rate Limit Notice",
                    "body": "[error] Free Tier API quota / rate limit reached. Please wait a moment before sending your next request.",
                    "items": [],
                    "actions": [],
                    "auto_close": False,
                }, ensure_ascii=False)
            continue
        finally:
            if gui_session_started:
                from tools import vision_tools
                vision_tools._signal_ui_window("gui/end")

    err = {
        "display": "line",
        "title": "Execution Error",
        "body": f"Error: {last_exc}",
        "items": [],
        "actions": [],
        "auto_close": False,
    }
    return json.dumps(err)
