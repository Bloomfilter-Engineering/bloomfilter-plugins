from __future__ import annotations

import json
import os
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any

_TOOL_OUTPUT_CAP: int = 32_000
_EFFORT_TOKENS: frozenset[str] = frozenset(
    {
        "none",
        "minimal",
        "light",
        "low",
        "medium",
        "high",
        "xhigh",
        "extra",
        "max",
        "ultra",
    }
)
_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_SKILL_PATH_RE = re.compile(r"[/\\]skills[/\\]([^/\\]+)[/\\]SKILL\.md$", re.IGNORECASE)
_SUBAGENT_CONVERSATION_RE = re.compile(r'"conversationId"\s*:\s*"([^"]+)"')
_SUBAGENT_LOG_URI_RE = re.compile(r'"logAbsoluteUri"\s*:\s*"([^"]+)"')
_SYSTEM_SENDER_RE = re.compile(r"\[Message\][^\n]*\bsender=([A-Za-z0-9_-]+)")
_STEP_HEADER_RE = re.compile(
    r"^(?:Created At: [^\n]*\n)?(?:Completed At: [^\n]*\n)?", re.MULTILINE
)


def resolve_transcript_file(transcript_path: str) -> str:
    """Prefer sibling transcript_full.jsonl over truncated transcript.jsonl.

    Args:
        transcript_path: Path reported by Antigravity in hook stdin.

    Returns:
        Best readable transcript file path, or '' when none exists.
    """
    if not transcript_path:
        return ""
    directory = os.path.dirname(transcript_path)
    full_candidate = os.path.join(directory, "transcript_full.jsonl")
    if os.path.isfile(full_candidate):
        return full_candidate
    if os.path.isfile(transcript_path):
        return transcript_path
    return ""


def _read_jsonl_rows(file_path: str) -> list[dict[str, Any]]:
    """Read valid JSON object lines from a JSONL transcript file.

    Args:
        file_path: Absolute path to transcript.jsonl or transcript_full.jsonl.

    Returns:
        List of parsed JSON dicts in file order.
    """
    if not file_path or not os.path.isfile(file_path):
        return []
    rows: list[dict[str, Any]] = []
    try:
        with open(file_path, encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    record = json.loads(stripped)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, dict):
                    rows.append(record)
    except OSError:
        return []
    return rows


def detect_surface(transcript_path: str = "", artifact_dir: str = "") -> str:
    """Identify the Antigravity surface from its product-specific data path.

    Args:
        transcript_path: transcriptPath from hook stdin.
        artifact_dir: artifactDirectoryPath from hook stdin.

    Returns:
        One of 'antigravity-cli', 'antigravity-ide', or 'antigravity'.
    """
    combined = f"{transcript_path} {artifact_dir}".replace("\\", "/").lower()
    if "/antigravity-cli/" in combined:
        return "antigravity-cli"
    if "/antigravity-ide/" in combined:
        return "antigravity-ide"
    return "antigravity"


def extract_user_prompt(raw_content: str) -> str:
    """Extract clean user prompt text from an Antigravity USER_INPUT step.

    Args:
        raw_content: Raw content field from a USER_INPUT transcript row.

    Returns:
        Cleaned user request string without XML wrapper tags.
    """
    if not isinstance(raw_content, str):
        return ""
    match = _USER_REQUEST_RE.search(raw_content)
    if match:
        return match.group(1).strip()
    return raw_content.strip()


def extract_effort_from_model(model: str) -> str:
    """Parse trailing effort/thinking qualifier from an Antigravity model id.

    Args:
        model: Resolved model id (e.g. 'gemini-4-neon-high').

    Returns:
        Normalized effort string (e.g. 'high', 'xhigh'), or '' when absent.
    """
    if not isinstance(model, str) or not model.strip():
        return ""
    normalized = model.strip().lower()
    if normalized.endswith("-extra-high"):
        return "xhigh"
    parts = re.split(r"[-_]+", normalized)
    if len(parts) >= 2 and parts[-1] in _EFFORT_TOKENS:
        return parts[-1]
    return ""


def _clean_tool_output(raw_content: Any) -> str:
    """Strip Antigravity timestamp headers and cap oversized tool output text.

    Args:
        raw_content: Raw content field from a GENERIC transcript row.

    Returns:
        Cleaned tool output string capped at _TOOL_OUTPUT_CAP characters.
    """
    if not isinstance(raw_content, str):
        return ""
    cleaned = _STEP_HEADER_RE.sub("", raw_content, count=1)
    if len(cleaned) > _TOOL_OUTPUT_CAP:
        return cleaned[:_TOOL_OUTPUT_CAP]
    return cleaned


def _is_compact_transcript(resolved_path: str) -> bool:
    """Return True when resolved_path is compact transcript.jsonl rather than transcript_full.jsonl.

    Compact transcript.jsonl JSON-encodes string tool argument values (e.g. '\"foo\"'),
    whereas transcript_full.jsonl stores native JSON values.

    Args:
        resolved_path: Resolved absolute transcript file path.

    Returns:
        True for compact transcript.jsonl, False for transcript_full.jsonl.
    """
    return os.path.basename(resolved_path) != "transcript_full.jsonl"


def _decode_tool_args(raw_args: Any, compact: bool = True) -> dict[str, Any]:
    """Decode tool_calls[].args from transcript.jsonl or transcript_full.jsonl.

    In compact transcript.jsonl, argument values are JSON-encoded strings
    (e.g. '\"foo\"', '[\"id\"]'). In transcript_full.jsonl, values are already
    native JSON types and must be preserved verbatim (including strings that
    happen to contain valid JSON like \"true\" or \"123\").

    Args:
        raw_args: Raw args dict from a transcript tool_calls entry.
        compact: Whether the source file is compact transcript.jsonl.

    Returns:
        Normalized tool arguments dict.
    """
    if not isinstance(raw_args, dict):
        return {}
    if not compact:
        return dict(raw_args)
    decoded: dict[str, Any] = {}
    for key, value in raw_args.items():
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
                decoded[key] = parsed
                continue
            except (json.JSONDecodeError, ValueError):
                pass
        decoded[key] = value
    return decoded


def _file_uri_to_path(uri: str) -> str:
    """Convert a file:// URI from invoke_subagent output to a local path.

    Args:
        uri: file:// URI string.

    Returns:
        Decoded filesystem path, or '' when invalid.
    """
    if not isinstance(uri, str) or not uri.startswith("file://"):
        return ""
    parsed = urllib.parse.urlparse(uri)
    path = urllib.parse.unquote(parsed.path)
    if os.name == "nt" and len(path) >= 3 and path[0] == "/" and path[2] == ":":
        path = path[1:]
    return path


def _compaction_model(rows: list[dict[str, Any]], step_index: int) -> str:
    """Name the model behind a CHECKPOINT row, which carries none itself.

    When the context is full, Antigravity has the model summarise it and writes
    the answer as a CHECKPOINT row with its own token counts. In captured rows that
    call read the previous call's whole context from cache. Gemini's caching guide
    asks for the same model on every request to keep cache hits
    (ai.google.dev/gemini-api/docs/caching), so the previous call's model made it.

    Args:
        rows: Parsed transcript rows for the conversation.
        step_index: step_index of the CHECKPOINT row.

    Returns:
        The model id of the last PLANNER_RESPONSE before the row, or '' when the
        transcript holds none.
    """
    for row in reversed(rows):
        row_step = row.get("step_index")
        if (
            row.get("type") == "PLANNER_RESPONSE"
            and row.get("model")
            and isinstance(row_step, int)
            and row_step < step_index
        ):
            return row["model"]
    return ""


def _safe_int(value: Any) -> int:
    """Coerce a non-negative integer token count safely.

    Args:
        value: Raw token field value.

    Returns:
        Non-negative int, defaulting to 0 on invalid values.
    """
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float):
        return max(0, int(value))
    return 0


def _add_token_counts(turn: dict[str, Any], row: dict[str, Any]) -> None:
    """Add one model call's token counts to a subagent turn's totals.

    Args:
        turn: The turn being built, updated in place.
        row: The transcript row of the call.

    Returns:
        None.
    """
    for field in (
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_creation_tokens",
    ):
        turn[field] += _safe_int(row.get(field))


def lookup_latest_user_input(
    transcript_path: str, initial_num_steps: int | None
) -> tuple[int | None, str]:
    """Find the most recent explicit USER_INPUT step at or before initial_num_steps.

    Used to distinguish a genuine new user turn from a SYSTEM_MESSAGE wakeup
    (such as a background subagent finishing and waking the parent conversation):
    a wakeup has no new USER_INPUT step after the previous TurnStart.

    Args:
        transcript_path: Path to transcript.jsonl.
        initial_num_steps: initialNumSteps from PreInvocation(invocationNum=0).

    Returns:
        Tuple of (step_index_or_none, cleaned_prompt_text).
    """
    resolved = resolve_transcript_file(transcript_path)
    rows = _read_jsonl_rows(resolved)
    if not rows:
        return None, ""

    target_step = initial_num_steps if isinstance(initial_num_steps, int) else len(rows)
    for row in reversed(rows):
        step_index = row.get("step_index")
        if isinstance(step_index, int) and step_index > target_step:
            continue
        if row.get("type") == "USER_INPUT":
            return (
                step_index if isinstance(step_index, int) else None,
                extract_user_prompt(row.get("content", "")),
            )
    return None, ""


def _parse_iso_utc(raw_timestamp: str) -> datetime | None:
    """Parse an ISO-8601 timestamp string into an aware UTC datetime.

    Args:
        raw_timestamp: Timestamp string (with 'Z' or numeric offset).

    Returns:
        Aware UTC datetime, or None when unparseable.
    """
    if not isinstance(raw_timestamp, str) or not raw_timestamp.strip():
        return None
    normalized = raw_timestamp.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def clamp_timestamp_after(
    raw_timestamp: str, floor_timestamp: str, offset_ms: int = 1
) -> str:
    """Ensure a transcript-derived timestamp never sorts before floor_timestamp.

    Antigravity writes transcript.jsonl created_at at 1-second precision while
    hook envelopes stamp received_at with microseconds. Without clamping, a
    synthesized envelope (THINKING, AgentMessage, SubagentStart) whose
    transcript second matches TurnStart sorts before TurnStart and lands outside
    the turn.

    Args:
        raw_timestamp: Candidate ISO timestamp from transcript.jsonl.
        floor_timestamp: Lower-bound ISO timestamp (e.g. TurnStart received_at).
        offset_ms: Milliseconds to add above floor_timestamp when clamping.

    Returns:
        Original raw_timestamp when already strictly after floor_timestamp,
        otherwise floor_timestamp + offset_ms in ISO format.
    """
    floor = _parse_iso_utc(floor_timestamp)
    if floor is None:
        return raw_timestamp
    min_allowed = floor + timedelta(milliseconds=offset_ms)
    parsed = _parse_iso_utc(raw_timestamp)
    if parsed is None or parsed < min_allowed:
        return min_allowed.isoformat()
    return raw_timestamp


def clamp_thinking_timestamps(
    thinking_blocks: list[dict[str, Any]], turn_started_at: str
) -> list[dict[str, Any]]:
    """Ensure thinking block timestamps never sort before the turn's USER_MESSAGE.

    Args:
        thinking_blocks: List of thinking dicts with optional started_at.
        turn_started_at: ISO timestamp from the turn's TurnStart envelope.

    Returns:
        Updated list of thinking dicts with clamped started_at timestamps.
    """
    for idx, block in enumerate(thinking_blocks):
        block["started_at"] = clamp_timestamp_after(
            block.get("started_at", ""), turn_started_at, offset_ms=idx + 1
        )
    return thinking_blocks


def extract_session_title(rows: list[dict[str, Any]]) -> str:
    """Derive a clean session title from the first explicit USER_INPUT row.

    Args:
        rows: Parsed transcript rows for the conversation.

    Returns:
        Single-line title capped at 80 characters, or '' when none found.
    """
    for row in rows:
        if row.get("type") == "USER_INPUT":
            prompt = extract_user_prompt(row.get("content", ""))
            collapsed = " ".join(prompt.split())
            if collapsed:
                return collapsed[:80]
    return ""


def lookup_tool_result(
    transcript_path: str, step_idx: int | None
) -> tuple[str | None, int | None]:
    """Find tool output and exit_code for a completed tool step in transcript.

    Args:
        transcript_path: Path to transcript.jsonl.
        step_idx: stepIdx from PostToolUse payload.

    Returns:
        Tuple of (tool_output_or_none, exit_code_or_none).
    """
    if not isinstance(step_idx, int):
        return None, None
    resolved = resolve_transcript_file(transcript_path)
    rows = _read_jsonl_rows(resolved)
    for row in reversed(rows):
        if row.get("step_index") == step_idx:
            output = _clean_tool_output(row.get("content", ""))
            exit_code = row.get("exit_code")
            return (
                output if output else None,
                exit_code if isinstance(exit_code, int) else None,
            )
    return None, None


def _classify_skill_source(path: str) -> str:
    """Classify a SKILL.md path as builtin, user, or project.

    Args:
        path: Absolute file path passed to read_file.

    Returns:
        'builtin', 'user', or 'project'.
    """
    normalized = path.replace("\\", "/").lower()
    if "/builtin/skills/" in normalized:
        return "builtin"
    if "/.gemini/" in normalized:
        return "user"
    return "project"


def parse_turn(
    transcript_path: str,
    conversation_id: str,
    start_step: int = 0,
    termination_reason: str = "",
    end_step: int | None = None,
    include_unreplied_subagents: bool = False,
) -> dict[str, Any] | None:
    """Parse one Antigravity turn's slice from transcript.jsonl / transcript_full.jsonl.

    Args:
        transcript_path: Path to transcript.jsonl from hook stdin.
        conversation_id: Antigravity conversationId.
        start_step: First transcript step_index belonging to this turn.
        termination_reason: Stop hook terminationReason string.
        end_step: Optional exclusive upper bound on step_index (used when
            closing an interrupted turn before a new USER_INPUT begins).
        include_unreplied_subagents: When True (final fullyIdle Stop), also
            emit spawned subagents whose transcript exists on disk even if
            they never sent a SYSTEM_MESSAGE reply back to the parent.

    Returns:
        Dict with keys api_calls, thinking, assistant_messages, skills,
        completed_subagents, and session_title; or None when transcript is
        unavailable.
    """
    resolved = resolve_transcript_file(transcript_path)
    is_compact = _is_compact_transcript(resolved)
    rows = _read_jsonl_rows(resolved)
    if not rows:
        return None

    turn_rows = [
        row
        for row in rows
        if isinstance(row.get("step_index"), int)
        and row["step_index"] >= start_step
        and (end_step is None or row["step_index"] < end_step)
    ]
    if not turn_rows:
        return None

    api_calls: list[dict[str, Any]] = []
    thinking_blocks: list[dict[str, Any]] = []
    assistant_messages: list[dict[str, Any]] = []
    skills_seen: set[str] = set()
    skills: list[dict[str, str]] = []

    for row in turn_rows:
        is_compaction = row.get("type") == "CHECKPOINT"
        if row.get("type") != "PLANNER_RESPONSE" and not is_compaction:
            continue
        step_index = row.get("step_index", 0)
        created_at = row.get("created_at") or ""
        model = (
            _compaction_model(rows, step_index)
            if is_compaction
            else row.get("model") or ""
        )
        input_tokens = _safe_int(row.get("input_tokens"))
        output_tokens = _safe_int(row.get("output_tokens"))
        cache_read_tokens = _safe_int(row.get("cache_read_tokens"))
        cache_creation_tokens = _safe_int(row.get("cache_creation_tokens"))

        if model or input_tokens or output_tokens or cache_read_tokens:
            call_entry: dict[str, Any] = {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_tokens": cache_read_tokens,
                "cache_creation_tokens": cache_creation_tokens,
                "model": model,
                "response_id": f"{conversation_id}:step:{step_index}",
            }
            effort = extract_effort_from_model(model)
            if effort:
                call_entry["effort"] = effort
            api_calls.append(call_entry)
        if is_compaction:
            # Only its cost belongs to the turn: the summary is the model's note to
            # itself, not an answer to the user.
            continue

        thinking_text = row.get("thinking")
        if isinstance(thinking_text, str) and thinking_text.strip():
            thinking_blocks.append(
                {
                    "position": len(thinking_blocks),
                    "content": thinking_text.strip(),
                    "encrypted": False,
                    "started_at": created_at,
                }
            )

        content_text = row.get("content")
        if isinstance(content_text, str) and content_text.strip():
            assistant_messages.append({"text": content_text, "timestamp": created_at})

        for tool_call in row.get("tool_calls") or []:
            if not isinstance(tool_call, dict):
                continue
            if tool_call.get("name") != "read_file":
                continue
            args = _decode_tool_args(tool_call.get("args"), compact=is_compact)
            file_path = args.get("Path") or args.get("path") or ""
            if isinstance(file_path, str):
                match = _SKILL_PATH_RE.search(file_path)
                if match:
                    skill_name = match.group(1)
                    if skill_name not in skills_seen:
                        skills_seen.add(skill_name)
                        skills.append(
                            {
                                "name": skill_name,
                                "source": _classify_skill_source(file_path),
                                "invocation": "auto",
                            }
                        )

    if api_calls and termination_reason:
        api_calls[-1]["stop_reason"] = termination_reason

    subagent_rows = (
        rows
        if end_step is None
        else [
            row
            for row in rows
            if not isinstance(row.get("step_index"), int)
            or row["step_index"] < end_step
        ]
    )
    completed_subagents = _discover_completed_subagents(
        subagent_rows,
        include_unreplied=include_unreplied_subagents,
        compact=is_compact,
    )

    return {
        "api_calls": api_calls,
        "thinking": thinking_blocks,
        "assistant_messages": assistant_messages,
        "skills": skills,
        "completed_subagents": completed_subagents,
        "session_title": extract_session_title(rows),
    }


def _last_row_timestamp(transcript_path: str) -> str:
    """Return the latest non-empty created_at timestamp from a transcript file.

    Args:
        transcript_path: Path to a subagent's transcript.jsonl or
            transcript_full.jsonl.

    Returns:
        ISO timestamp string, or '' when unavailable.
    """
    resolved = resolve_transcript_file(transcript_path)
    rows = _read_jsonl_rows(resolved)
    for row in reversed(rows):
        created_at = row.get("created_at")
        if isinstance(created_at, str) and created_at.strip():
            return created_at.strip()
    return ""


def _discover_completed_subagents(
    rows: list[dict[str, Any]],
    include_unreplied: bool = False,
    compact: bool = True,
) -> list[dict[str, Any]]:
    """Find subagents spawned in this conversation that have finished.

    Matches invoke_subagent tool results (carrying conversationId and
    logAbsoluteUri) against:
    1. SYSTEM_MESSAGE replies from those subagent senders (normal completion).
    2. Explicit ``manage_subagents`` ``kill`` / ``kill_all`` calls (terminated
       before sending a SYSTEM_MESSAGE back to the parent).
    3. When ``include_unreplied`` is True (final fullyIdle Stop), any remaining
       spawned subagent whose transcript file exists on disk.

    Args:
        rows: Parent conversation transcript rows up to the turn boundary.
        include_unreplied: Whether to include unreplied spawns that have a
            transcript on disk when the parent is fully idle.
        compact: Whether rows came from compact transcript.jsonl.

    Returns:
        List of dicts with agent_id, agent_type, initial_prompt,
        transcript_path, spawn_step, started_at, ended_at, and
        last_assistant_message.
    """
    spawns: dict[str, dict[str, Any]] = {}
    # Map each invoke_subagent call to its exact expected GENERIC step_index
    # (planner_step + 1 + tool_idx) so missing, malformed, or out-of-order rows
    # fail closed instead of mis-pairing a later read_file result.
    expected_spawn_steps: dict[int, tuple[str, str]] = {}
    replied: dict[str, tuple[str, str]] = {}
    killed_at: dict[str, str] = {}

    for row in rows:
        row_type = row.get("type")
        created_at = row.get("created_at") or ""
        step_index = row.get("step_index")

        if row_type == "PLANNER_RESPONSE":
            for tool_idx, tool_call in enumerate(row.get("tool_calls") or []):
                if not isinstance(tool_call, dict):
                    continue
                tool_name = tool_call.get("name") or ""
                if tool_name == "invoke_subagent" and isinstance(step_index, int):
                    args = _decode_tool_args(tool_call.get("args"), compact=compact)
                    agent_type = args.get("Role") or args.get("TypeName") or "subagent"
                    initial_prompt = args.get("Prompt") or ""
                    expected_spawn_steps[step_index + 1 + tool_idx] = (
                        str(agent_type),
                        initial_prompt if isinstance(initial_prompt, str) else "",
                    )
                elif tool_name == "manage_subagents":
                    args = _decode_tool_args(tool_call.get("args"), compact=compact)
                    action = args.get("Action") or args.get("action")
                    if action == "kill":
                        conv_ids = (
                            args.get("ConversationIds")
                            or args.get("conversationIds")
                            or []
                        )
                        if isinstance(conv_ids, list):
                            for cid in conv_ids:
                                if (
                                    isinstance(cid, str)
                                    and cid in spawns
                                    and cid not in replied
                                ):
                                    killed_at[cid] = created_at
                    elif action == "kill_all":
                        for cid in spawns:
                            if cid not in replied and cid not in killed_at:
                                killed_at[cid] = created_at

        elif row_type == "GENERIC":
            if not isinstance(step_index, int):
                continue
            spawn_meta = expected_spawn_steps.pop(step_index, None)
            if spawn_meta is None or row.get("status") == "ERROR":
                continue
            agent_type, initial_prompt = spawn_meta
            content = row.get("content")
            if not isinstance(content, str) or "logAbsoluteUri" not in content:
                continue
            conv_match = _SUBAGENT_CONVERSATION_RE.search(content)
            uri_match = _SUBAGENT_LOG_URI_RE.search(content)
            if conv_match and uri_match:
                agent_id = conv_match.group(1)
                transcript_file = _file_uri_to_path(uri_match.group(1))
                normalized_path = transcript_file.replace("\\", "/")
                if (
                    not transcript_file
                    or ".." in normalized_path.split("/")
                    or f"/{agent_id}/.system_generated/logs/" not in normalized_path
                ):
                    continue
                spawns[agent_id] = {
                    "agent_id": agent_id,
                    "agent_type": agent_type,
                    "initial_prompt": initial_prompt,
                    "transcript_path": transcript_file,
                    "spawn_step": step_index,
                    "started_at": created_at,
                }

        elif row_type == "SYSTEM_MESSAGE":
            content = row.get("content")
            if not isinstance(content, str):
                continue
            sender_match = _SYSTEM_SENDER_RE.search(content)
            if not sender_match:
                continue
            sender_id = sender_match.group(1)
            if sender_id in spawns:
                content_marker = " content="
                marker_index = content.find(content_marker)
                last_message = (
                    content[marker_index + len(content_marker) :].strip()
                    if marker_index >= 0
                    else ""
                )
                if last_message.endswith("</SYSTEM_MESSAGE>"):
                    last_message = last_message[: -len("</SYSTEM_MESSAGE>")].strip()
                replied[sender_id] = (created_at, last_message)

    completed: list[dict[str, Any]] = []
    for agent_id, spawn in spawns.items():
        if agent_id in replied:
            reply_time, last_message = replied[agent_id]
            record = dict(spawn)
            record["ended_at"] = reply_time or spawn["started_at"]
            record["last_assistant_message"] = last_message
            completed.append(record)
        elif agent_id in killed_at:
            record = dict(spawn)
            record["ended_at"] = (
                killed_at[agent_id]
                or _last_row_timestamp(spawn["transcript_path"])
                or spawn["started_at"]
            )
            record["last_assistant_message"] = ""
            completed.append(record)
        elif include_unreplied and resolve_transcript_file(spawn["transcript_path"]):
            record = dict(spawn)
            record["ended_at"] = (
                _last_row_timestamp(spawn["transcript_path"]) or spawn["started_at"]
            )
            record["last_assistant_message"] = ""
            completed.append(record)

    return completed


def parse_subagent_conversation(
    transcript_path: str, subagent_id: str = "", initial_prompt: str = ""
) -> dict[str, Any] | None:
    """Parse an Antigravity subagent transcript into the backend child-session shape.

    Args:
        transcript_path: Path to the subagent's transcript.jsonl or
            transcript_full.jsonl.
        subagent_id: Subagent conversation ID for response_id synthesis.
        initial_prompt: Task prompt passed to invoke_subagent in the parent
            conversation (used when the child transcript has no USER_INPUT row).

    Returns:
        Dict ``{"turns": [...]}``, or None when no turns can be parsed.
    """
    resolved = resolve_transcript_file(transcript_path)
    is_compact = _is_compact_transcript(resolved)
    rows = _read_jsonl_rows(resolved)
    if not rows:
        return None

    turns: list[dict[str, Any]] = []
    current_turn: dict[str, Any] | None = None
    pending_tool_calls: list[dict[str, Any]] = []

    def _flush_turn() -> None:
        nonlocal current_turn, pending_tool_calls
        if current_turn is not None:
            turns.append(current_turn)
            current_turn = None
            pending_tool_calls = []

    for row in rows:
        row_type = row.get("type")
        created_at = row.get("created_at") or ""
        step_index = row.get("step_index", 0)

        if row_type == "USER_INPUT":
            _flush_turn()
            current_turn = {
                "user_prompt": extract_user_prompt(row.get("content", "")),
                "agent_response": "",
                "model": "",
                "effort": "",
                "response_id": "",
                "started_at": created_at,
                "ended_at": created_at,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_creation_tokens": 0,
                "tool_calls": [],
                "thinking": [],
            }
            continue

        if current_turn is None:
            current_turn = {
                "user_prompt": initial_prompt,
                "agent_response": "",
                "model": "",
                "effort": "",
                "response_id": "",
                "started_at": created_at,
                "ended_at": created_at,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_creation_tokens": 0,
                "tool_calls": [],
                "thinking": [],
            }

        if row_type == "PLANNER_RESPONSE":
            model = row.get("model") or ""
            if model:
                current_turn["model"] = model
                effort = extract_effort_from_model(model)
                if effort:
                    current_turn["effort"] = effort
            current_turn["response_id"] = (
                f"{subagent_id}:step:{step_index}"
                if subagent_id
                else f"step:{step_index}"
            )
            _add_token_counts(current_turn, row)
            if created_at:
                current_turn["ended_at"] = created_at

            thinking_text = row.get("thinking")
            if isinstance(thinking_text, str) and thinking_text.strip():
                current_turn["thinking"].append(
                    {
                        "position": len(current_turn["thinking"]),
                        "content": thinking_text.strip(),
                        "encrypted": False,
                        "started_at": created_at,
                    }
                )

            content_text = row.get("content")
            if isinstance(content_text, str) and content_text.strip():
                current_turn["agent_response"] = content_text

            for idx, tool_call in enumerate(row.get("tool_calls") or []):
                if not isinstance(tool_call, dict):
                    continue
                record = {
                    "tool_name": tool_call.get("name", ""),
                    "tool_input": _decode_tool_args(
                        tool_call.get("args"), compact=is_compact
                    ),
                    "tool_output": "",
                    "tool_call_id": f"{subagent_id or 'sub'}:{step_index}:{idx}",
                    "started_at": created_at,
                }
                current_turn["tool_calls"].append(record)
                pending_tool_calls.append(record)

        elif row_type == "CHECKPOINT":
            # A context compaction: a model call like any other, by the same model.
            _add_token_counts(current_turn, row)
            if not current_turn["model"]:
                model = _compaction_model(rows, step_index)
                current_turn["model"] = model
                current_turn["effort"] = extract_effort_from_model(model)
            if created_at:
                current_turn["ended_at"] = created_at

        elif row_type == "GENERIC" and pending_tool_calls:
            pending_tool_calls.pop(0)["tool_output"] = _clean_tool_output(
                row.get("content", "")
            )
            if created_at:
                current_turn["ended_at"] = created_at

    _flush_turn()
    return {"turns": turns} if turns else None
