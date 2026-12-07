"""Handle Xiaomi's browser-cookie login for the HealthMi cloud adapter."""

import base64
import hashlib
import json
import re
import secrets
import webbrowser
from urllib.parse import urljoin, urlsplit

import httpx
from mi_fitness_mcp.adapters.mi_fitness_cloud import MiFitnessCloudAdapter

ACCOUNT_URL = "https://account.xiaomi.com"
HEALTH_SID = "miothealth"
SCAN_TIMEOUT = 120.0


class MiLoginError(RuntimeError):
    """A login error whose message can be displayed without exposing credentials."""


async def request_login_stage(client, url, stage, **kwargs):
    try:
        return await client.get(url, **kwargs)
    except httpx.TimeoutException as exc:
        raise MiLoginError(f"{stage}连接超时。请检查网络或代理后重试。") from exc
    except httpx.ProxyError as exc:
        raise MiLoginError(f"{stage}的代理连接失败。请检查系统代理。") from exc
    except httpx.RequestError as exc:
        raise MiLoginError(f"{stage}连接失败（{type(exc).__name__}）。请检查网络或代理。") from exc


def read_login_json(response, stage):
    if not response.is_success:
        raise MiLoginError(f"{stage}返回 HTTP {response.status_code}。")
    try:
        payload = json.loads(response.text.lstrip().removeprefix("&&&START&&&"))
    except ValueError as exc:
        raise MiLoginError(f"{stage}未返回可解析的登录结果。") from exc
    if not isinstance(payload, dict):
        raise MiLoginError(f"{stage}返回了意外的登录结果。")
    code = payload.get("code")
    if code in (70016, "70016") and stage == "小米账号接口":
        raise MiLoginError("小米账号拒绝登录（code=70016）。可加 --qr-login 使用扫码授权。")
    if code not in (0, "0", None):
        code_text = f"（code={code}）" if re.fullmatch(r"-?[0-9]{1,10}", str(code)) else ""
        raise MiLoginError(f"{stage}拒绝登录{code_text}。请在小米账号页面检查是否要求额外验证。")
    return payload


def xiaomi_url(value):
    if isinstance(value, str):
        try:
            parsed = urlsplit(value)
        except ValueError:
            pass
        else:
            if parsed.scheme == "https" and (parsed.hostname or "").endswith((".mi.com", ".xiaomi.com")):
                return value
    raise MiLoginError("小米账号接口返回了无效的授权地址。")


def show_scan_page(url):
    try:
        opened = webbrowser.open(url, new=2)
    except (OSError, webbrowser.Error):
        opened = False
    if not opened:
        print(f"请在浏览器打开小米授权页面：{url}", flush=True)


def response_cookies(response):
    cookies = {}
    for header in response.headers.get_list("set-cookie"):
        name, separator, value = header.split(";", 1)[0].partition("=")
        if separator and value and (name != "serviceToken" or value != HEALTH_SID):
            cookies[name] = value
    return cookies


class SleepCloudAdapter(MiFitnessCloudAdapter):
    login_problem: str | None = None

    async def _login_with_token(self, user_id: str, pass_token: str) -> None:
        self.login_problem = None
        try:
            await self._exchange_health_session(user_id, pass_token)
        except MiLoginError as exc:
            # The upstream connect() method catches the exception and returns False.
            self.login_problem = str(exc)
            raise

    async def _exchange_health_session(self, user_id: str, pass_token: str) -> None:
        response = await request_login_stage(
            self._client,
            ACCOUNT_URL + "/pass/serviceLogin",
            "小米账号接口",
            params={"_json": "true", "sid": HEALTH_SID},
            headers={"Cookie": f"userId={user_id}; passToken={pass_token}"},
        )
        payload = read_login_json(response, "小米账号接口")
        self.pass_token = payload.get("passToken") or pass_token
        await self._install_health_session(
            xiaomi_url(payload.get("location")), payload.get("ssecurity"),
            str(payload.get("userId") or user_id), payload.get("cUserId"),
        )

    async def connect_qr(self):
        """Ask Xiaomi for a QR challenge and use the session approved on the phone."""
        self._client = httpx.AsyncClient(timeout=self.http_timeout, follow_redirects=False)
        # Xiaomi ties the challenge and the long poll to the same device ID.
        headers = {"Cookie": f"deviceId={secrets.token_hex(8).upper()}"}
        stage = "小米扫码接口"
        response = await request_login_stage(
            self._client, ACCOUNT_URL + "/longPolling/loginUrl", stage,
            params={"sid": HEALTH_SID, "_json": "true"}, headers=headers,
        )
        challenge = read_login_json(response, stage)
        poll_url = xiaomi_url(challenge.get("lp"))
        qr_url = xiaomi_url(challenge.get("qr"))
        print("请用手机上的米家 App 扫描浏览器中的小米二维码，并在手机上确认登录。", flush=True)
        show_scan_page(qr_url)

        stage = "小米扫码确认接口"
        response = await request_login_stage(
            self._client, poll_url, stage, headers=headers, timeout=SCAN_TIMEOUT,
        )
        payload = read_login_json(response, stage)
        if payload.get("securityStatus") not in (None, 0, "0"):
            verification = payload.get("notificationUrl")
            if isinstance(verification, str) and verification:
                show_scan_page(xiaomi_url(urljoin(ACCOUNT_URL, verification)))
            raise MiLoginError("小米要求额外的账号验证。请在小米页面完成验证后重新运行 --qr-login。")

        identity = response_cookies(response)
        user_id = str(payload.get("userId") or identity.get("userId") or "")
        c_user_id = payload.get("cUserId") or identity.get("cUserId")
        try:
            pragma = json.loads(response.headers.get("extension-pragma", "{}"))
        except ValueError:
            pragma = {}
        if not isinstance(pragma, dict):
            pragma = {}
        nonce = payload.get("nonce")
        if nonce is None:
            nonce = pragma.get("nonce")
        security = payload.get("ssecurity") or pragma.get("ssecurity")
        nonce_text = str(nonce).strip()
        if not user_id or not re.fullmatch(r"-?[0-9]{1,20}", nonce_text) or not isinstance(security, str):
            raise MiLoginError("扫码确认后未收到完整的健康会话信息。请重新运行 --qr-login。")

        # QR login's STS exchange needs its own client signature; Cookie login uses the URL as issued.
        digest = hashlib.sha1(f"nonce={int(nonce_text)}&{security}".encode()).digest()
        location = httpx.URL(xiaomi_url(payload.get("location"))).copy_merge_params({
            "clientSign": base64.b64encode(digest).decode("ascii"),
            "_userIdNeedEncrypt": "true",
        })
        await self._install_health_session(location, security, user_id, c_user_id)
        self._connected = True

    async def _install_health_session(self, location, security, user_id, c_user_id):
        try:
            security_key = base64.b64decode(security, validate=True)
        except (TypeError, ValueError) as exc:
            raise MiLoginError("小米账号接口未下发完整的健康会话信息。") from exc
        if not security_key:
            raise MiLoginError("小米账号接口返回了无效的健康会话信息。")

        # The STS response itself can set the session cookie on a redirect.
        session_response = await request_login_stage(self._client, location, "小米健康会话接口")
        if not (session_response.is_success or session_response.is_redirect):
            raise MiLoginError(f"小米健康会话接口返回 HTTP {session_response.status_code}。")
        cookies = response_cookies(session_response)
        service_token = cookies.get(f"{HEALTH_SID}_serviceToken") or cookies.get("serviceToken")
        if not service_token:
            raise MiLoginError("小米健康会话接口未下发 serviceToken。请重新授权后重试。")

        cookies["serviceToken"] = service_token
        cookies.setdefault("userId", user_id)
        if c_user_id:
            cookies.setdefault("cUserId", str(c_user_id))
        self.user_id = user_id
        self._ssecurity = security_key
        self._cookies = "; ".join(f"{name}={value}" for name, value in cookies.items())
