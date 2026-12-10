#!/usr/bin/env python3
"""Grade hands-on modules by running their command-line steps."""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAV = ROOT / "content/modules/ROOT/nav.adoc"
PAGES = ROOT / "content/modules/ROOT/pages"

# AsciiDoc attributes are {name}. Skip ${name}, %{http_code}, and jsonpath {end}.
ATTR = re.compile(r"(?<![%$])\{([A-Za-z][A-Za-z0-9_-]*)\}")
NOT_ATTR = {"end"}
XREF = re.compile(r"xref:([^[\]]+\.adoc)\[")
SOURCE = re.compile(r"^\[source,([A-Za-z0-9_+-]+)[^\]]*role=execute\]")
SHELL_LANGS = {"bash", "sh", "shell"}
SECRET_KEY = re.compile(r"password|token|secret|passwd", re.I)


TRACKS = ("101", "201", "301", "acs", "tssc", "virt", "lwjava")


def module_id(filename):
    stem = filename[:-5] if filename.endswith(".adoc") else filename
    match = re.match(r"^(?:101|201|301|acs|tssc|virt|lwjava)-\d+", stem)
    if match:
        return match.group(0)
    return stem


def track_of(label):
    for track in TRACKS:
        if label == track or label.startswith(track + "-"):
            return track
    return "other"


def nav_pages():
    seen = set()
    pages = []
    for line in NAV.read_text().splitlines():
        match = XREF.search(line)
        if not match:
            continue
        name = match.group(1)
        if name in seen:
            continue
        if name == "index.adoc" or name == "rhda-shift-left.adoc":
            continue
        if "INDEX" in name or name.startswith("appendix-"):
            continue
        seen.add(name)
        pages.append(name)
    return pages


def is_ui_line(line):
    if "Click each step" in line or "Click-ops" in line:
        return False
    stripped = line.strip()
    if stripped.startswith(". Click") or stripped.startswith("*Click") or stripped.startswith("* Click"):
        return True
    return re.search(r"(^|\s)Click (the|on|Next|your)\b", line) is not None


def parse_page(text):
    shell_blocks = []
    other_execute = False
    ui = False
    pending = None
    capturing = False
    shell_capture = False
    buf = []
    for line in text.splitlines():
        if capturing:
            if line.strip() == "----":
                body = "\n".join(buf).strip()
                if shell_capture and body:
                    shell_blocks.append(body + "\n")
                capturing = False
                buf = []
            else:
                buf.append(line)
            continue
        if not capturing and is_ui_line(line):
            ui = True
        if pending:
            if line.strip() == "":
                continue
            if line.strip() == "----":
                capturing = True
                shell_capture = pending == "shell"
                pending = None
                buf = []
                continue
            pending = None
        source = SOURCE.match(line.strip())
        if source:
            pending = "shell" if source.group(1) in SHELL_LANGS else "other"
            if pending == "other":
                other_execute = True
    return shell_blocks, other_execute, ui


def load_json_attrs(raw):
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    attrs = {}
    for key, value in data.items():
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            attrs[str(key)] = str(value)
    return attrs


def showroom_userdata():
    try:
        raw = subprocess.check_output(
            [
                "oc", "get", "cm", "-A",
                "--field-selector", "metadata.name=showroom-userdata",
                "-o", "json",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return {}
    try:
        items = json.loads(raw).get("items") or []
    except json.JSONDecodeError:
        return {}
    items.sort(key=lambda item: 0 if item.get("metadata", {}).get("namespace", "").startswith("showroom") else 1)
    for item in items:
        text = (item.get("data") or {}).get("user_data.yml") or ""
        attrs = load_json_attrs(text)
        if attrs:
            return attrs
    return {}


def cluster_fallback():
    try:
        domain = subprocess.check_output(
            [
                "oc", "get", "ingress.config.openshift.io", "cluster",
                "-o", "jsonpath={.spec.domain}",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return {}
    if not domain:
        return {}
    hosts = {
        "openshift_cluster_ingress_domain": domain,
        "quay_url": f"registry-quay-quay.{domain}",
        "quay_console_url": f"https://registry-quay-quay.{domain}",
        "quay_user": "admin",
        "quay_admin_username": "admin",
        "acs_host": f"central-reencrypt-stackrox.{domain}",
        "acs_route": f"https://central-reencrypt-stackrox.{domain}",
        "acs_portal_username": "admin",
        "openshift_gitops_url": f"https://openshift-gitops-server-openshift-gitops.{domain}",
        "openshift_gitops_user": "admin",
        "gitea_url": f"https://gitea.{domain}",
        "gitea_username": "student",
        "keycloak_url": f"https://sso-tpa.{domain}",
        "keycloak_admin_username": "admin",
        "keycloak_username": "tpa-user",
        "rhtpa_url": f"https://server-trusted-profile-analyzer.{domain}",
        "rhtpa_username": "tpa-user",
        "rhdh_url": f"https://backstage-developer-hub-rhdh.{domain}",
        "workshop_user_suffix": "1",
    }
    try:
        console = subprocess.check_output(
            [
                "oc", "get", "route", "console", "-n", "openshift-console",
                "-o", "jsonpath=https://{.spec.host}",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        console = ""
    if console:
        hosts["openshift_console_url"] = console
        hosts["web_console_url"] = console
        hosts["openshift_cluster_console_url"] = console
    return hosts


CLUSTER_KEYS = {
    "openshift_cluster_ingress_domain",
    "quay_url",
    "quay_console_url",
    "quay_user",
    "quay_admin_username",
    "acs_host",
    "acs_route",
    "acs_portal_username",
    "openshift_gitops_url",
    "openshift_gitops_user",
    "gitea_url",
    "gitea_username",
    "keycloak_url",
    "keycloak_admin_username",
    "keycloak_username",
    "rhtpa_url",
    "rhtpa_username",
    "rhdh_url",
    "workshop_user_suffix",
    "openshift_console_url",
    "web_console_url",
    "openshift_cluster_console_url",
}


def defined_attribute_names():
    names = set(CLUSTER_KEYS)
    antora = ROOT / "content/antora.yml"
    in_attr = False
    for line in antora.read_text().splitlines():
        if line.startswith("  attributes:"):
            in_attr = True
            continue
        if not in_attr:
            continue
        if line and not line.startswith(" "):
            break
        match = re.match(r"^    ([A-Za-z0-9_-]+):", line)
        if match:
            names.add(match.group(1))
    partial = ROOT / "content/modules/ROOT/partials/_attributes.adoc"
    if partial.is_file():
        for line in partial.read_text().splitlines():
            match = re.match(r"^:([A-Za-z0-9_-]+):", line)
            if match:
                names.add(match.group(1))
    return names


def static_attribute_values():
    values = {}
    antora = ROOT / "content/antora.yml"
    in_attr = False
    for line in antora.read_text().splitlines():
        if line.startswith("  attributes:"):
            in_attr = True
            continue
        if not in_attr:
            continue
        if line and not line.startswith(" "):
            break
        match = re.match(r"^    ([A-Za-z0-9_-]+):\s*(.*)$", line)
        if not match:
            continue
        key, raw = match.group(1), match.group(2).strip()
        if not raw or raw[0] in {"|", ">", "[", "{"}:
            continue
        if raw[0] in {"'", '"'} and raw[-1] == raw[0]:
            raw = raw[1:-1]
        if "{" in raw:
            continue
        values[key] = raw
    partial = ROOT / "content/modules/ROOT/partials/_attributes.adoc"
    if partial.is_file():
        for line in partial.read_text().splitlines():
            match = re.match(r"^:([A-Za-z0-9_-]+):\s*(.*)$", line)
            if not match:
                continue
            key, raw = match.group(1), match.group(2).strip()
            if not raw or "{" in raw:
                continue
            values.setdefault(key, raw)
    return values


def env_file_attrs():
    path = Path.home() / ".acs-roadshow" / "env"
    if not path.is_file():
        return {}
    found = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line.startswith("export "):
            continue
        body = line[len("export "):]
        if "=" not in body:
            continue
        key, value = body.split("=", 1)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key == "QUAY_URL":
            found["quay_url"] = value
        elif key == "QUAY_USER":
            found["quay_user"] = value
    return found


def load_attrs():
    attrs = static_attribute_values()
    showroom = showroom_userdata()
    if showroom:
        attrs.update(showroom)
    else:
        attrs.update(cluster_fallback())
    for key, value in env_file_attrs().items():
        attrs.setdefault(key, value)
    return attrs


def substitute(text, attrs):
    def repl(match):
        key = match.group(1)
        if key in NOT_ATTR:
            return match.group(0)
        value = attrs.get(key)
        if isinstance(value, str):
            return value
        return match.group(0)

    for _ in range(5):
        updated = ATTR.sub(repl, text)
        if updated == text:
            return text
        text = updated
    return text


def unresolved(text, known):
    return sorted(
        name for name in set(ATTR.findall(text))
        if name not in NOT_ATTR and name in known
    )


def redact(text, attrs):
    redacted = text
    for key, value in attrs.items():
        if not value or not SECRET_KEY.search(key):
            continue
        redacted = redacted.replace(value, "***")
    return redacted


def failed_command(trace):
    last = ""
    last_oc = ""
    for line in trace.splitlines():
        if not line.startswith("+"):
            continue
        command = re.sub(r"^\++\s*", "", line).strip()
        if (
            not command
            or command.startswith("echo __BLOCK_")
            or command.startswith("set ")
            or command.startswith("cd ")
            or command.startswith("source ")
            or command.startswith("grade_")
            or command.startswith("local ")
            or command.startswith("printf ")
            or command.startswith("for ")
            or command.startswith("if ")
        ):
            continue
        last = command
        if command.startswith("oc ") or " oc " in command:
            last_oc = command
    return last_oc or last


def logical_lines(block):
    current = []
    for line in block.splitlines():
        code = line.split("#", 1)[0].rstrip()
        if not code.strip():
            continue
        current.append(code.strip().rstrip("\\").strip())
        if not line.rstrip().endswith("\\"):
            yield " ".join(current)
            current = []
    if current:
        yield " ".join(current)


def oc_verb(command):
    parts = command.split()
    if not parts or parts[0] != "oc":
        return None
    index = 1
    valued = {"-n", "--namespace", "--context", "--kubeconfig", "--cluster", "--user", "--as"}
    while index < len(parts):
        token = parts[index]
        if token in valued and index + 1 < len(parts):
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        return token
    return None


def interactive_command(block):
    """Commands that wait for a person or never exit on their own."""
    for command in logical_lines(block):
        if re.match(r"^\s*(?:nano|vi|vim)\b", command) or re.search(r"\btmux\b.*\battach\b", command):
            return command
        verb = oc_verb(command)
        if verb == "edit":
            return command
        if verb == "logs" and re.search(r"(?:^|\s)(?:-f|--follow)(?:\s|$)", command):
            return command
        if verb == "get" and re.search(r"(?:^|\s)(?:-w|--watch)(?:\s|$)", command):
            return command
    return None


def split_runnable(blocks):
    runnable = []
    for block in blocks:
        command = interactive_command(block)
        if command:
            return runnable, command
        runnable.append(block)
    return runnable, None


def rewrite_block(block):
    """Let expected denials finish, and wait out containers that are still starting."""
    heredoc_end = None
    rewritten = []
    lines = block.splitlines()
    index = 0
    while index < len(lines):
        if heredoc_end:
            rewritten.append(lines[index])
            if lines[index].strip() == heredoc_end:
                heredoc_end = None
            index += 1
            continue
        group = [lines[index]]
        while group[-1].rstrip().endswith("\\") and index + 1 < len(lines):
            index += 1
            group.append(lines[index])
        heredoc = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", group[-1])
        if heredoc:
            heredoc_end = heredoc.group(1)
        flat = " ".join(part.rstrip("\\").strip() for part in group).strip()
        code = re.sub(r"\s+#.*", "", flat).strip()
        verb = oc_verb(code) if code and not code.startswith("#") else None
        plain = verb and "||" not in code and "|" not in code and "<<" not in code
        if verb == "wait" and "<<" not in code:
            group[0] = re.sub(r"^(\s*)oc\b", r"\1grade_oc_wait", group[0], count=1)
        elif plain and verb == "new-project" and re.match(r"oc new-project\b", code):
            group[0] = re.sub(r"^(\s*)oc new-project\b", r"\1grade_new_project", group[0], count=1)
        elif plain and verb == "rollout" and re.search(r"(?:^|\s)restart(?:\s|$)", code):
            group[0] = re.sub(r"^(\s*)oc\b", r"\1grade_rollout_restart oc", group[0], count=1)
        elif plain and (
            verb in {"create", "expose", "run"}
            or (verb == "set" and re.search(r"(?:^|\s)volume(?:\s|$)", code))
        ):
            # Re-runs hit AlreadyExists for create/expose/run, and "volume already exists" for --add.
            group[0] = re.sub(r"^(\s*)oc\b", r"\1grade_allow_exists oc", group[0], count=1)
        elif plain and verb == "auth" and re.search(r"(?:^|\s)can-i(?:\s|$)", code):
            group[0] = "grade_allow_denial " + group[0].lstrip()
        elif plain and verb in {"logs", "exec"}:
            group[0] = "grade_retry_not_ready " + group[0].lstrip()
        rewritten.extend(group)
        index += 1
    return "\n".join(rewritten) + "\n"


HELPERS = r"""
grade_new_project() {
  set +x
  set +e
  output=$(oc new-project "$@" 2>&1)
  status=$?
  set -e
  printf '%s\n' "$output"
  if [[ "$status" -eq 0 ]]; then
    set -x
    return 0
  fi
  if printf '%s\n' "$output" | grep -q AlreadyExists; then
    oc project "$1"
    set -x
    return 0
  fi
  set -x
  return "$status"
}
grade_rollout_restart() {
  set +x
  local attempt output status
  for attempt in 1 2 3 4 5; do
    set +e
    output=$("$@" 2>&1)
    status=$?
    set -e
    printf '%s\n' "$output"
    if [[ "$status" -eq 0 ]]; then
      set -x
      return 0
    fi
    if ! printf '%s\n' "$output" | grep -q 'within the past second'; then
      set -x
      return "$status"
    fi
    sleep 2
  done
  set -x
  return 1
}
grade_allow_exists() {
  set +x
  set +e
  output=$("$@" 2>&1)
  status=$?
  set -e
  printf '%s\n' "$output"
  if [[ "$status" -eq 0 ]]; then
    set -x
    return 0
  fi
  if printf '%s\n' "$output" | grep -Eq 'AlreadyExists|already exists'; then
    set -x
    return 0
  fi
  set -x
  return "$status"
}
grade_allow_denial() {
  set +x
  set +e
  "$@"
  local status=$?
  set -e
  set -x
  if [[ "$status" -gt 1 ]]; then
    return "$status"
  fi
  # can-i exits 1 for "no". That if-test would otherwise become this function's status.
  return 0
}
grade_retry_not_ready() {
  set +x
  local attempt output status
  for attempt in $(seq 1 36); do
    set +e
    output=$("$@" 2>&1)
    status=$?
    set -e
    printf '%s\n' "$output"
    if [[ "$status" -eq 0 ]]; then
      set -x
      return 0
    fi
    if ! printf '%s\n' "$output" | grep -Eq 'waiting to start|ContainerCreating|container not found|unable to upgrade connection|not found'; then
      set -x
      return "$status"
    fi
    printf 'grade: waiting for the container (%s/36)\n' "$attempt"
    sleep 5
  done
  set -x
  return 1
}
grade_timeout_secs() {
  local raw="${1//\"/}"
  raw="${raw//\'/}"
  if [[ "$raw" =~ ^([0-9]+)s$ ]]; then
    echo "${BASH_REMATCH[1]}"
  elif [[ "$raw" =~ ^([0-9]+)m$ ]]; then
    echo $(( BASH_REMATCH[1] * 60 ))
  elif [[ "$raw" =~ ^([0-9]+)h$ ]]; then
    echo $(( BASH_REMATCH[1] * 3600 ))
  elif [[ "$raw" =~ ^([0-9]+)$ ]]; then
    echo "$raw"
  else
    echo 30
  fi
}
grade_wait_failed() {
  local resource="$1"
  shift
  local raw
  raw=$(oc "$@" get "$resource" -o json 2>/dev/null || true)
  [[ -n "$raw" ]] || return 1
  if printf '%s' "$raw" | python3 -c '
import json, sys
try:
    obj = json.loads(sys.stdin.read())
except json.JSONDecodeError:
    raise SystemExit(1)
status = obj.get("status") or {}
if status.get("phase") in ("Failed", "Error"):
    raise SystemExit(0)
for cond in status.get("conditions") or []:
    kind = str(cond.get("type") or "")
    state = cond.get("status")
    reason = str(cond.get("reason") or "")
    if kind == "Failed" and state == "True":
        raise SystemExit(0)
    if kind == "Succeeded" and state == "False" and reason not in (
        "", "Running", "Pending", "Started", "ResolvingTaskRef"
    ):
        raise SystemExit(0)
raise SystemExit(1)
'
  then
    return 0
  fi
  return 1
}
grade_oc_wait() {
  set +x
  local -a args=("$@")
  local -a short=()
  local -a getflags=()
  local timeout_secs=30
  local resource=""
  local replaced=0
  local i=0
  local arg
  while [[ $i -lt ${#args[@]} ]]; do
    arg="${args[$i]}"
    case "$arg" in
      -n|--namespace)
        getflags+=(-n "${args[$((i + 1))]}")
        short+=("$arg" "${args[$((i + 1))]}")
        i=$((i + 2))
        ;;
      -n*)
        getflags+=(-n "${arg#-n}")
        short+=("$arg")
        i=$((i + 1))
        ;;
      --namespace=*)
        getflags+=(-n "${arg#*=}")
        short+=("$arg")
        i=$((i + 1))
        ;;
      --timeout)
        timeout_secs="$(grade_timeout_secs "${args[$((i + 1))]}")"
        short+=(--timeout 5s)
        replaced=1
        i=$((i + 2))
        ;;
      --timeout=*)
        timeout_secs="$(grade_timeout_secs "${arg#*=}")"
        short+=(--timeout=5s)
        replaced=1
        i=$((i + 1))
        ;;
      */*)
        if [[ "$arg" != --* ]]; then
          resource="$arg"
        fi
        short+=("$arg")
        i=$((i + 1))
        ;;
      *)
        short+=("$arg")
        i=$((i + 1))
        ;;
    esac
  done
  if [[ "$replaced" -eq 0 ]]; then
    short+=(--timeout=5s)
  fi
  local deadline=$((SECONDS + timeout_secs))
  local next_note=$SECONDS
  local output status
  while (( SECONDS < deadline )); do
    if [[ -n "$resource" ]] && grade_wait_failed "$resource" "${getflags[@]}"; then
      printf 'grade: %s failed\n' "$resource"
      oc "${getflags[@]}" get "$resource" \
        -o jsonpath='{range .status.conditions[*]}{.type}={.status} {.reason} {.message}{"\n"}{end}' \
        2>/dev/null || true
      set -x
      return 1
    fi
    if (( SECONDS >= next_note )); then
      printf 'grade: still waiting for %s (%ss left)\n' "${resource:-the condition}" "$((deadline - SECONDS))"
      next_note=$((SECONDS + 60))
    fi
    set +e
    output=$(oc "${short[@]}" 2>&1)
    status=$?
    set -e
    if [[ "$status" -eq 0 ]]; then
      printf '%s\n' "$output"
      set -x
      return 0
    fi
    if ! printf '%s\n' "$output" | grep -Eq 'timed out|NotFound|not found'; then
      printf '%s\n' "$output"
      set -x
      return "$status"
    fi
    sleep 5
  done
  printf 'grade: timed out after %ss waiting for %s\n' "$timeout_secs" "${resource:-the condition}"
  set -x
  return 1
}
"""


def run_blocks(blocks, log):
    lines = [
        "set -e",
        # No "set -o pipefail": module steps are written for the interactive
        # Showroom terminal, which does not set it. With pipefail, any
        # "cmd | head -n" where cmd outputs more than n lines fails the module
        # -- head exits first, cmd dies on SIGPIPE (141), and the pipeline
        # reports that. That is a grading artifact, not a broken step.
        'cd "$HOME"',
        HELPERS.strip(),
        'if [[ -f "$HOME/.acs-roadshow/env" ]]; then',
        '  source "$HOME/.acs-roadshow/env"',
        "fi",
        "set -x",
    ]
    for index, block in enumerate(blocks):
        lines.append(f"echo __BLOCK_START_{index}__")
        lines.append(rewrite_block(block).rstrip("\n"))
        lines.append(f"echo __BLOCK_OK_{index}__")
    script = "\n".join(lines) + "\n"
    with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as handle:
        handle.write(script)
        script_path = handle.name
    start = log.tell()
    log.flush()
    try:
        completed = subprocess.run(
            ["bash", script_path],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        log.flush()
        with open(log.name, errors="replace") as handle:
            handle.seek(start)
            trace_text = handle.read()
        ok_marker = f"__BLOCK_OK_{len(blocks) - 1}__"
        finished = completed.returncode == 0 and ok_marker in trace_text
        command = "" if finished else failed_command(trace_text)
        notes = [
            line for line in trace_text.splitlines()
            if line.strip() and not line.startswith("+") and "__BLOCK_" not in line
        ]
        return finished, completed.returncode, command, notes[-12:], trace_text
    finally:
        os.unlink(script_path)


DISPLAY = {
    "passed": "passed",
    "Needs review": "needs attention",
    "error": "error",
}

# Keep in step with the module check in setup/lab-cleanup.sh.
CLEANUP_ID = re.compile(
    r"^(?:0[0-7]|acs-0[0-7]|101-[0-9]{2}|201-[0-9]{2}|301-[0-9]{2}"
    r"|tssc-0[0-9]|tssc-1[0-8]|module-0[1-9]|module-1[0-8]|virt-0[0-7])$"
)


def reset_module(label, log):
    """Run that module's cleanup before its steps, without marking it complete."""
    script = ROOT / "setup" / "lab-cleanup.sh"
    if not script.is_file() or not CLEANUP_ID.fullmatch(label):
        return True, ""
    log.write(f"\n== reset {label}\n")
    log.flush()
    completed = subprocess.run(
        ["bash", str(script), "--module", label, "--reset"],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    output = completed.stdout or ""
    log.write(output)
    if output and not output.endswith("\n"):
        log.write("\n")
    log.flush()
    if completed.returncode != 0:
        tail = "\n".join(output.splitlines()[-12:])
        return False, tail or f"cleanup exit {completed.returncode}"
    return True, ""


def grade_page(name, attrs, dry_run, log):
    label = module_id(name)
    text = (PAGES / name).read_text()
    blocks, other_execute, ui = parse_page(text)
    if ui:
        return label, "Needs review", "UI steps", ""
    if other_execute:
        return label, "Needs review", "non-shell command", ""
    if not blocks:
        return label, "Needs review", "no command-line steps", ""
    rendered = [substitute(block, attrs) for block in blocks]
    known = defined_attribute_names() | set(attrs)
    missing = sorted({name for block in rendered for name in unresolved(block, known)})
    if missing:
        shown = ", ".join("{" + item + "}" for item in missing)
        return label, "Needs review", f"unresolved {shown}", ""
    runnable, blocked = split_runnable(rendered)
    if dry_run:
        if blocked:
            return label, "Needs review", f"interactive: {blocked}", ""
        return label, "passed", f"dry-run, {len(rendered)} commands", ""
    log.write(f"\n== {label}\n")
    log.flush()
    reset_ok, reset_detail = reset_module(label, log)
    if not reset_ok:
        return label, "error", reset_detail, ""
    if runnable:
        finished, code, command, notes, _trace = run_blocks(runnable, log)
        if not finished:
            command = redact(command or f"exit {code}", attrs)
            notes = [redact(line, attrs) for line in notes]
            detail = command if not notes else command + "\n" + "\n".join(notes)
            return label, "error", detail, ""
    if blocked:
        return label, "Needs review", f"interactive: {blocked}", ""
    return label, "passed", "", ""


def main():
    parser = argparse.ArgumentParser(description="Grade hands-on modules in nav order.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Classify modules and substitute attributes without running commands.",
    )
    parser.add_argument(
        "--log",
        help="Directory for one log per track. The terminal prints one grade per module.",
    )
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="MODULE",
        help="Grade only these module ids (repeatable), for example --only 101-04",
    )
    parser.add_argument(
        "--track",
        action="append",
        default=[],
        choices=TRACKS,
        help="Grade only these tracks (repeatable), for example --track acs",
    )
    args = parser.parse_args()
    if not NAV.is_file():
        print(f"nav not found: {NAV}", file=sys.stderr)
        return 2
    stamp = datetime.datetime.now().strftime("%Y%m%dT%H%M%S")
    log_dir = Path(args.log) if args.log else ROOT / "tests"
    log_dir.mkdir(parents=True, exist_ok=True)
    attrs = load_attrs()
    counts = {"passed": 0, "Needs review": 0, "error": 0}
    track_counts = {}
    current_track = None
    log = None

    def summary_line(bucket):
        return (
            f"Summary: {bucket['passed']} passed, "
            f"{bucket['Needs review']} needs attention, {bucket['error']} error"
        )

    def close_log():
        if log is None or current_track is None:
            return
        log.write("\n" + summary_line(track_counts[current_track]) + "\n")
        log.close()

    try:
        selected = set(args.only)
        tracks = set(args.track)
        for name in nav_pages():
            label = module_id(name)
            if selected and label not in selected:
                continue
            if tracks and track_of(label) not in tracks:
                continue
            track = track_of(label)
            if track != current_track:
                close_log()
                current_track = track
                track_counts[track] = {"passed": 0, "Needs review": 0, "error": 0}
                log_path = log_dir / f"grade-{track}-{stamp}.log"
                log = log_path.open("w")
                print(f"Log {track}: {log_path}", flush=True)
            label, grade, detail, _trace = grade_page(name, attrs, args.dry_run, log)
            counts[grade] += 1
            track_counts[track][grade] += 1
            shown = DISPLAY[grade]
            suffix = "  (interactive)" if detail.startswith("interactive:") else ""
            print(f"{label}  {shown}{suffix}", flush=True)
            log.write(f"GRADE {label} {shown}\n")
            if detail and grade != "passed":
                log.write(detail + "\n")
            log.flush()
        close_log()
        log = None
    except KeyboardInterrupt:
        close_log()
        print("\nStopped.", flush=True)
        return 130
    print(summary_line(counts), flush=True)
    return 1 if counts["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
