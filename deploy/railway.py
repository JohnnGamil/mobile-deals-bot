"""Puts the bot on Railway's Free plan (no card), or updates it there. Run it again any time: it goes on from
whatever is already done.

    venv\\Scripts\\python deploy\\railway.py

The first time it opens the browser for you to sign in to Railway (with GitHub), nothing else is asked. The bot token
goes from your .env straight into the service's variables, over the Railway CLI you signed in to.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from datetime import date
from pathlib import Path

from shared import ROOT, add_server, say, settings, source, stop, wait_ready

PROJECT, SERVICE, PORT = "pricebot", "bot", 8080
# settings the server gets from .env as they are (the rest are in the Dockerfile)
FROM_ENV = ("BOT_TOKEN", "BOT_CONTACT", "OWNER_CHAT_ID", "WEBAPP_URL", "AMAZON_TAG", "CHANNEL_ID", "FAVORITE_BRANDS",
            "OTHER_MIN_DROP", "OTHER_MIN_PRICE", "BOT_USERNAME")


def cli(*args: str, given: str | None = None, show: bool = False, timeout: float = 900):
    """The Railway CLI, through npx. Its files stay beside the bot, not on C:."""
    npx = shutil.which("npx")
    if not npx:
        stop("محتاج Node.js على الجهاز: https://nodejs.org")
    env = {**os.environ, "npm_config_cache": str(ROOT / ".npm-cache"), "npm_config_update_notifier": "false"}
    return subprocess.run([npx, "-y", "@railway/cli@latest", *args], input=given, env=env, timeout=timeout, text=True,
                          encoding="utf-8", errors="replace", capture_output=not show, cwd=ROOT)


def ask(query: str, **variables):
    """One GraphQL call as the signed-in user. The variables go through stdin: the token is never in a command line."""
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "q.graphql"
        f.write_text(query, encoding="utf-8")
        r = cli("api", "--file", str(f), "--variables", "@-", "--compact", given=json.dumps(variables), timeout=120)
    try:
        answer = json.loads(r.stdout[r.stdout.index("{"):])
    except ValueError:
        stop("Railway مردّش زي ما متوقع: " + (r.stderr or r.stdout).strip()[-300:])
    if answer.get("errors"):
        stop("Railway رفض: " + "; ".join(e.get("message", "?") for e in answer["errors"])[:300])
    return answer.get("data", answer)


ME = """query { me { workspaces { id name plan customer { isTrialing trialDaysRemaining remainingUsageCreditBalance
        billingPeriod { start end } } projects(first: 100) { edges { node { id name } } } } } }"""
PROJECT_Q = """query($id: String!) { project(id: $id) { environments(first: 20) { edges { node { id name } } }
        services(first: 50) { edges { node { id name } } } volumes(first: 20) { edges { node { id name } } } } }"""
PROJECT_NEW = "mutation($input: ProjectCreateInput!) { projectCreate(input: $input) { id } }"
SERVICE_NEW = "mutation($input: ServiceCreateInput!) { serviceCreate(input: $input) { id } }"
VOLUME_NEW = "mutation($input: VolumeCreateInput!) { volumeCreate(input: $input) { id } }"
DOMAINS_Q = """query($p: String!, $e: String!, $s: String!) { domains(projectId: $p, environmentId: $e, serviceId: $s)
        { serviceDomains { domain } } }"""
DOMAIN_NEW = "mutation($input: ServiceDomainCreateInput!) { serviceDomainCreate(input: $input) { domain } }"
VARS_Q = "query($p: String!, $e: String!, $s: String) { variables(projectId: $p, environmentId: $e, serviceId: $s) }"
VARS_SET = "mutation($input: VariableCollectionUpsertInput!) { variableCollectionUpsert(input: $input) }"
TUNE = """mutation($s: String!, $e: String, $input: ServiceInstanceUpdateInput!)
        { serviceInstanceUpdate(serviceId: $s, environmentId: $e, input: $input) }"""
DEPLOYS_Q = """query($input: DeploymentListInput!) { deployments(first: 1, input: $input) { edges { node { id status } } } }"""


def nodes(connection: dict) -> list[dict]:
    return [e["node"] for e in connection["edges"]]


def main() -> None:
    env = settings()
    if cli("whoami", timeout=300).returncode:
        say("🔑 هيتفتح المتصفح: ادخل على Railway بحساب GitHub بتاعك ووافق، وارجع هنا.\n")
        if cli("login", show=True, timeout=1200).returncode:
            stop("الدخول على Railway مكملش. شغّل الأمر تاني.")
    space = ask(ME)["me"]["workspaces"][0]
    customer = space.get("customer") or {}
    say(f"✔ دخلت على Railway (الخطة: {space['plan']}"
        + (f"، فاضل {customer['trialDaysRemaining']} يوم في التجربة" if customer.get("isTrialing") else "") + ")")

    found = next((p for p in nodes(space["projects"]) if p["name"] == PROJECT), None)
    project = found["id"] if found else ask(PROJECT_NEW, input={"name": PROJECT, "workspaceId": space["id"]})["projectCreate"]["id"]
    have = ask(PROJECT_Q, id=project)["project"]
    place = nodes(have["environments"])[0]["id"]
    service = next((s["id"] for s in nodes(have["services"]) if s["name"] == SERVICE), None)
    if service is None:
        service = ask(SERVICE_NEW, input={"projectId": project, "name": SERVICE, "environmentId": place})["serviceCreate"]["id"]
    if not nodes(have["volumes"]):
        ask(VOLUME_NEW, input={"projectId": project, "serviceId": service, "environmentId": place, "mountPath": "/data"})
    domains = ask(DOMAINS_Q, p=project, e=place, s=service)["domains"]["serviceDomains"]
    domain = domains[0]["domain"] if domains else ask(
        DOMAIN_NEW, input={"serviceId": service, "environmentId": place, "targetPort": PORT})["serviceDomainCreate"]["domain"]
    url = f"https://{domain}"
    say("✔ المشروع والمساحة والعنوان جاهزين")

    old = ask(VARS_Q, p=project, e=place, s=service)["variables"] or {}
    began = (customer.get("billingPeriod") or {}).get("start") or date.today().isoformat()
    ask(VARS_SET, input={"projectId": project, "environmentId": place, "serviceId": service, "skipDeploys": True, "variables": {
        **{k: env[k] for k in FROM_ENV if env.get(k)}, "PORT": str(PORT), "BOOT_REPO": env.get("SYNC_REPO", ""),
        "PUBLIC_URL": url, "SERVERS": ",".join([url, *[u for u in env.get("SERVERS", "").split(",") if u and "railway.app" not in u]]),
        "BUDGET_USD": old.get("BUDGET_USD", "5"), "BUDGET_START": str(began)[:10]}})
    ask(TUNE, s=service, e=place, input={"healthcheckPath": "/health", "healthcheckTimeout": 300, "sleepApplication": False,
                                         "restartPolicyType": "ON_FAILURE", "restartPolicyMaxRetries": 10})
    say("✔ الإعدادات اتحطت")

    with tempfile.TemporaryDirectory(dir=ROOT / "tmp" if (ROOT / "tmp").is_dir() else None) as tmp:
        version = source(Path(tmp))
        say(f"⏳ برفع النسخة {version} وببنيها هناك (3 لـ 5 دقايق)...")
        # the folder is a clean copy (no .env): without --no-gitignore the bot's own .gitignore above it drops VERSION
        r = cli("up", tmp, "--path-as-root", "--no-gitignore", "--ci", "-p", project, "-s", service, "-e", place, "-m", version)
        if r.returncode:
            stop("البناء فشل:\n" + "\n".join((r.stdout + r.stderr).strip().splitlines()[-15:]))
    end, state = time.time() + 600, ""
    while time.time() < end:
        found = nodes(ask(DEPLOYS_Q, input={"projectId": project, "environmentId": place, "serviceId": service})["deployments"])
        state = found[0]["status"] if found else ""
        if state in ("SUCCESS", "FAILED", "CRASHED"):
            break
        time.sleep(6)
    if state != "SUCCESS":
        stop(f"النسخة الجديدة ماقامتش على Railway ({state or 'مفيش رد'}). افتح المشروع هناك وشوف Deploy Logs.")
    say("✔ اتبنت. مستني البوت يجيب الأسعار ويقوم...")
    wait_ready(url, 12, "لو الحساب جديد: Railway بيقفل النت على الحسابات اللي مش متأكد منها. "
                        "افتح railway.com وتأكد إنك داخل بـ GitHub، وبعدها شغّل الأمر تاني.", version)
    add_server(url, main=True)
    say("\n🎉 البوت شغال على Railway، والرسايل هتروح له لوحدها في خلال دقيقة.")
    if str(space["plan"]).upper() != "FREE" or customer.get("isTrialing"):
        say("📌 مهم: لما التجربة (30 يوم) تخلص، افتح railway.com ← Workspace ← Plans واختار Free. من غير كارت ومن غير فلوس.")


if __name__ == "__main__":
    main()
