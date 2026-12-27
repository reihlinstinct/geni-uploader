import sealedbox from "tweetnacl-sealedbox-js";
import { jwtVerify, SignJWT } from "jose";

const GENI = "https://www.geni.com/platform/oauth/";
const GH =
  "https://api.github.com/repos/reihlinstinct/geni-uploader/actions/secrets";
export const CONNECTIONS = Object.freeze({
  primary: Object.freeze({ access: "GENI_ACCESS_TOKEN", bundle: "GENI_OAUTH_REFRESH_BUNDLE", expectedOwner: "PRIMARY_OWNER_NODE" }),
  secondary: Object.freeze({ access: "GENI_SECONDARY_ACCESS_TOKEN", bundle: "GENI_SECONDARY_OAUTH_REFRESH_BUNDLE",
    expectedOwner: "SECONDARY_OWNER_NODE" }),
  tertiary: Object.freeze({ access: "GENI_TERTIARY_ACCESS_TOKEN", bundle: "GENI_TERTIARY_OAUTH_REFRESH_BUNDLE",
    expectedOwner: "TERTIARY_OWNER_NODE" }),
});
const COOKIE = "__Host-oauth-bind";
const RECEIPT_COOKIE = "__Host-connection-receipt";
const LOGIN_COOKIE = "__Host-login-bind";
const SESSION_COOKIE = "__Host-bootstrap-session";
const secureHeaders = {
  "cache-control": "no-store",
  "referrer-policy": "no-referrer",
  "content-security-policy":
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self' https://github.com https://www.geni.com",
  "content-type": "text/html; charset=utf-8",
  "x-content-type-options": "nosniff",
};
const STAGES = new Set([
  "setup",
  "github-origin",
  "github-state-issue",
  "github-cookie",
  "github-parameters",
  "github-state",
  "github-exchange",
  "github-exchange-transport",
  "github-exchange-http",
  "github-exchange-format",
  "github-exchange-credentials",
  "github-exchange-redirect",
  "github-exchange-code",
  "github-exchange-provider",
  "github-token-shape",
  "github-user",
  "github-revoke",
  "github-identity",
  "github-session",
  "geni-session",
  "geni-origin",
  "geni-state-issue",
  "geni-parameters",
  "geni-state",
  "geni-exchange",
  "geni-token-shape",
  "geni-owner",
  "discovery-owner-transport",
  "discovery-owner-http",
  "discovery-owner-format",
  "discovery-owner-provider",
  "discovery-owner-id",
  "discovery-owner-merge-missing",
  "discovery-owner-merge-status",
  "discovery-owner-merged",
  "discovery-owner-wrapper",
  "discovery-owner-name",
  "writer-key",
  "writer-bundle",
  "writer-access",
  "writer-finalize",
]);
const fail = () => {
  throw new Error("rejected");
};
const credential = (v) =>
  typeof v === "string" &&
  v.length > 0 &&
  v.length <= 16384 &&
  !/\s|[\x00-\x1f]/.test(v)
    ? v
    : fail();
const random = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(32)), (x) =>
    x.toString(16).padStart(2, "0"),
  ).join("");
const digest = async (v) =>
  Array.from(
    new Uint8Array(
      await crypto.subtle.digest("SHA-256", new TextEncoder().encode(v)),
    ),
    (x) => x.toString(16).padStart(2, "0"),
  ).join("");
const page = (body, status = 200, extra = {}) =>
  new Response(body, { status, headers: { ...secureHeaders, ...extra } });

const escapeHtml = (v) => v.replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function config(env) {
  if (env.DISCOVERY_ONLY !== undefined && env.DISCOVERY_ONLY !== "true") fail();
  if (env.SECONDARY_ONLY !== undefined && env.SECONDARY_ONLY !== "true") fail();
  if (env.SECONDARY_ONLY === "true" && (!/^profile-[0-9]{1,30}$/.test(env.SECONDARY_OWNER_NODE || "") || env.DISCOVERY_ONLY === "true")) fail();
  if (env.SECONDARY_ALLOW_UNKNOWN_MERGE !== undefined && env.SECONDARY_ALLOW_UNKNOWN_MERGE !== "true") fail();
  if (env.SECONDARY_ALLOW_UNKNOWN_MERGE === "true" &&
      (!/^profile-[0-9]{1,30}$/.test(env.SECONDARY_OWNER_NODE || "") || env.DISCOVERY_ONLY === "true")) fail();
  if (env.PRIMARY_ALLOW_UNKNOWN_MERGE !== undefined && env.PRIMARY_ALLOW_UNKNOWN_MERGE !== "true") fail();
  if (env.PRIMARY_ALLOW_UNKNOWN_MERGE === "true" &&
      (!/^profile-[0-9]{1,30}$/.test(env.PRIMARY_OWNER_NODE || "") || env.DISCOVERY_ONLY === "true")) fail();
  if (env.PRIMARY_ALLOW_UPLOAD_READY !== undefined && env.PRIMARY_ALLOW_UPLOAD_READY !== "true") fail();
  if (env.PRIMARY_ALLOW_UPLOAD_READY === "true" &&
      (!/^profile-[0-9]{1,30}$/.test(env.PRIMARY_OWNER_NODE || "") || env.DISCOVERY_ONLY === "true")) fail();
  const origin = new URL(env.CALLBACK_ORIGIN);
  // Enabling any additional destination also pins primary, preventing a wrong
  // button/account from replacing the existing primary connection.
  const ownerPins = Object.values(CONNECTIONS).map(c => env[c.expectedOwner]).filter(v => v !== undefined);
  if (ownerPins.length && (!/^profile-[0-9]{1,30}$/.test(env.PRIMARY_OWNER_NODE || "") ||
      ownerPins.some(v => typeof v !== "string" || !/^profile-[0-9]{1,30}$/.test(v)) ||
      new Set(ownerPins).size !== ownerPins.length)) fail();
  if (
    origin.protocol !== "https:" ||
    origin.origin !== env.CALLBACK_ORIGIN ||
    !/^[1-9][0-9]{0,19}$/.test(env.ALLOWED_GITHUB_ID) ||
    !/^[a-f0-9]{64}$/.test(env.SESSION_SIGNING_KEY)
  )
    fail();
  for (const name of [
    "GENI_CLIENT_ID",
    "GENI_APP_SECRET",
    "GITHUB_LOGIN_CLIENT_ID",
    "GITHUB_LOGIN_CLIENT_SECRET",
  ])
    credential(env[name]);
  if (env.DISCOVERY_ONLY !== "true") credential(env.GITHUB_WRITER);
  return {
    origin: origin.origin,
    redirect: origin.origin + "/callback",
    loginRedirect: origin.origin + "/login/callback",
  };
}

function cookieValue(request, name) {
  const items = (request.headers.get("Cookie") || "")
    .split(";")
    .map((x) => x.trim())
    .filter((x) => x.startsWith(name + "="));
  if (items.length !== 1) fail();
  return credential(items[0].slice(name.length + 1));
}
const cookieHeader = (name, value, age = 600) =>
  name +
  "=" +
  value +
  "; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=" +
  age;
const sessionKey = (env) => new TextEncoder().encode(env.SESSION_SIGNING_KEY);
async function identity(request, env, cfg) {
  const { payload } = await jwtVerify(
    cookieValue(request, SESSION_COOKIE),
    sessionKey(env),
    {
      algorithms: ["HS256"],
      issuer: cfg.origin,
      audience: "bootstrap-session",
      maxTokenAge: "10m",
      requiredClaims: ["exp", "iat", "sub", "jti"],
    },
  );
  if (
    payload.sub !== env.ALLOWED_GITHUB_ID ||
    !/^[a-f0-9]{64}$/.test(payload.jti)
  )
    fail();
  return payload.sub + ":" + payload.jti;
}
// Historical acknowledgement only: GitHub secrets are write-only to this producer.
async function completionReceipt(env, cfg, subject, destination, mode, transaction) {
  return new SignJWT({ destination, mode, transaction, outcome: "api-accepted" })
    .setProtectedHeader({ alg: "HS256" }).setSubject(subject)
    .setIssuer(cfg.origin).setAudience("connection-receipt")
    .setIssuedAt().setExpirationTime("10m").sign(sessionKey(env));
}
async function completionPage(request, env, cfg, subject) {
  const { payload } = await jwtVerify(cookieValue(request, RECEIPT_COOKIE), sessionKey(env), {
    algorithms: ["HS256"], issuer: cfg.origin, audience: "connection-receipt",
    maxTokenAge: "10m", requiredClaims: ["exp", "iat", "sub"],
  });
  if (payload.sub !== subject || payload.outcome !== "api-accepted" ||
      !Object.hasOwn(CONNECTIONS, payload.destination) ||
      !["ready", "custody"].includes(payload.mode) ||
      (payload.mode === "ready" && payload.destination !== "primary") ||
      !/^[a-f0-9]{64}$/.test(payload.transaction)) fail();
  const label = payload.mode === "ready" ? "Primary upload-ready request" : "Credential-storage-only request";
  return page("<h1>Connection request acknowledged</h1><p>" + label +
    "</p><p>GitHub accepted all three secret writes for this completed request. " +
    "This is a historical API acknowledgement, not secret readback or current readiness. " +
    "A later connection can replace these credentials. A separate read-only consumer check " +
    "must inspect the current state. Upload approval remains separate.</p>");
}
async function loginCallback(request, env, cfg, url, fetcher, diagnostic) {
  diagnostic.stage = "github-cookie";
  const cookie = cookieValue(request, LOGIN_COOKIE);
  if (!/^[a-f0-9]{64}$/.test(cookie)) fail();
  diagnostic.stage = "github-parameters";
  const code = callbackCode(url);
  diagnostic.stage = "github-state";
  const stored = await stateRequest(
    env,
    url.searchParams.get("state"),
    "consume",
    "github-login",
    await digest(cookie),
  );
  const verifier = stored.verifier;
  if (!/^[a-f0-9]{64}$/.test(verifier)) fail();
  diagnostic.stage = "github-exchange";
  const token = await githubExchange(fetcher, diagnostic, {
    method: "POST",
    redirect: "manual",
    headers: {
      "Content-Type": "application/x-www-form-urlencoded",
      Accept: "application/json",
      "User-Agent": "oauth-bootstrap",
    },
    body: new URLSearchParams({
      client_id: env.GITHUB_LOGIN_CLIENT_ID,
      client_secret: env.GITHUB_LOGIN_CLIENT_SECRET,
      code,
      redirect_uri: cfg.loginRedirect,
      code_verifier: verifier,
    }),
  });
  diagnostic.stage = "github-token-shape";
  credential(token.access_token);
  // This dedicated app requests no scopes. Refuse inherited or unexpected grants.
  let user;
  try {
    if (
      token.scope !== "" ||
      token.token_type !== "bearer" ||
      token.refresh_token
    )
      fail();
    diagnostic.stage = "github-user";
    user = await responseJson(
      await fetcher("https://api.github.com/user", {
        redirect: "manual",
        headers: {
          Authorization: "Bearer " + token.access_token,
          Accept: "application/vnd.github+json",
          "User-Agent": "oauth-bootstrap",
        },
      }),
    );
  } finally {
    // Revoke the transient identity token. Never persist it or refresh it.
    const previousStage = diagnostic.stage;
    diagnostic.stage = "github-revoke";
    const revoked = await fetcher(
      "https://api.github.com/applications/" +
        env.GITHUB_LOGIN_CLIENT_ID +
        "/token",
      {
        method: "DELETE",
        redirect: "manual",
        headers: {
          Authorization:
            "Basic " +
            btoa(
              env.GITHUB_LOGIN_CLIENT_ID + ":" + env.GITHUB_LOGIN_CLIENT_SECRET,
            ),
          Accept: "application/vnd.github+json",
          "Content-Type": "application/json",
          "User-Agent": "oauth-bootstrap",
        },
        body: JSON.stringify({ access_token: token.access_token }),
      },
    );
    if (revoked.status !== 204) fail();
    diagnostic.stage = previousStage;
  }
  diagnostic.stage = "github-identity";
  if (
    !Number.isSafeInteger(user.id) ||
    String(user.id) !== env.ALLOWED_GITHUB_ID ||
    user.type !== "User"
  )
    fail();
  diagnostic.stage = "github-session";
  const session = await new SignJWT({})
    .setProtectedHeader({ alg: "HS256", typ: "JWT" })
    .setIssuer(cfg.origin)
    .setAudience("bootstrap-session")
    .setSubject(String(user.id))
    .setJti(random())
    .setIssuedAt()
    .setExpirationTime("10m")
    .sign(sessionKey(env));
  const response = page("", 303, { location: cfg.origin + (stored.return_path === "/primary-ready" ? "/primary-ready" : "/") });
  response.headers.append("set-cookie", cookieHeader(SESSION_COOKIE, session));
  response.headers.append("set-cookie", cookieHeader(LOGIN_COOKIE, "", 0));
  return response;
}
function callbackCode(url) {
  if (
    url.searchParams.getAll("state").length !== 1 ||
    url.searchParams.getAll("code").length !== 1 ||
    url.searchParams.has("error") ||
    url.searchParams.has("status")
  )
    fail();
  return credential(url.searchParams.get("code"));
}

async function githubExchange(fetcher, diagnostic, options) {
  diagnostic.stage = "github-exchange-transport";
  const response = await fetcher(
    "https://github.com/login/oauth/access_token",
    options,
  );
  diagnostic.stage = response.ok
    ? "github-exchange-format"
    : "github-exchange-http";
  const raw = await response.text();
  if (raw.length > 65536) fail();
  let data;
  try {
    data = JSON.parse(raw);
  } catch {
    fail();
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) fail();
  if (data.error) {
    // Map exact known provider codes to our own fixed labels. Never reflect data.
    const known = new Map([
      ["incorrect_client_credentials", "github-exchange-credentials"],
      ["redirect_uri_mismatch", "github-exchange-redirect"],
      ["bad_verification_code", "github-exchange-code"],
    ]);
    diagnostic.stage = known.get(data.error) || "github-exchange-provider";
    fail();
  }
  if (!response.ok) fail();
  return data;
}

async function responseJson(response) {
  if (!response.ok) fail();
  const raw = await response.text();
  if (raw.length > 65536) fail();
  const data = JSON.parse(raw);
  if (!data || typeof data !== "object" || Array.isArray(data) || data.error)
    fail();
  return data;
}

async function writeSecret(name, value, env, fetcher, diagnostic, writeStage) {
  diagnostic.stage = "writer-key";
  if (!Object.values(CONNECTIONS).some((c) => c.access === name || c.bundle === name))
    fail();
  const headers = {
    Authorization: "Bearer " + env.GITHUB_WRITER,
    Accept: "application/vnd.github+json",
    "Content-Type": "application/json",
    "User-Agent": "oauth-bootstrap",
  };
  const key = await responseJson(
    await fetcher(GH + "/public-key", { headers, redirect: "manual" }),
  );
  const rawKey = Uint8Array.from(atob(key.key), (c) => c.charCodeAt(0));
  if (rawKey.length !== 32) fail();
  const cipher = sealedbox.seal(new TextEncoder().encode(value), rawKey);
  const encrypted = btoa(String.fromCharCode(...cipher));
  diagnostic.stage = writeStage;
  const response = await fetcher(GH + "/" + name, {
    method: "PUT",
    headers,
    redirect: "manual",
    body: JSON.stringify({ key_id: key.key_id, encrypted_value: encrypted }),
  });
  if (![201, 204].includes(response.status)) fail();
}

export class OneTimeState {
  constructor(state) {
    this.state = state;
  }
  async fetch(request) {
    const data = await request.json();
    const now = Date.now();
    if (new URL(request.url).pathname === "/issue") {
      if (
        typeof data.subject !== "string" ||
        !data.subject ||
        data.subject.length > 128 ||
        (data.payload?.purpose !== undefined && !["connect", "discover"].includes(data.payload.purpose)) ||
        (data.payload?.purpose === "discover" && data.payload.destination !== undefined) ||
        (data.payload?.purpose === "connect" && !Object.hasOwn(CONNECTIONS, data.payload.destination)) ||
        (data.payload?.destination !== undefined &&
          !Object.hasOwn(CONNECTIONS, data.payload.destination)) ||
        (data.payload?.mode !== undefined &&
          (data.payload.mode !== "ready" ||
            data.payload.purpose !== "connect" ||
            data.payload.destination !== "primary")) ||
        (data.payload?.return_path !== undefined &&
          (data.payload.return_path !== "/primary-ready" || !/^[a-f0-9]{64}$/.test(data.payload.verifier || "") || data.payload.purpose !== undefined || data.payload.mode !== undefined || data.payload.destination !== undefined)) ||
        (data.payload?.verifier !== undefined &&
          !/^[a-f0-9]{64}$/.test(data.payload.verifier)) ||
        !/^[a-f0-9]{64}$/.test(data.binding)
      )
        fail();
      const accepted = await this.state.storage.transaction(async (txn) => {
        if (await txn.get("entry")) return false;
        await txn.put("entry", {
          subject: data.subject,
          binding: data.binding,
          expires: now + 600000,
          payload: data.payload || {},
        });
        return true;
      });
      await this.state.storage.setAlarm(now + 600000);
      return new Response("", { status: accepted ? 201 : 409 });
    }
    if (new URL(request.url).pathname === "/consume") {
      const accepted = await this.state.storage.transaction(async (txn) => {
        const item = await txn.get("entry");
        if (
          !item ||
          item.expires < now ||
          item.subject !== data.subject ||
          item.binding !== data.binding
        )
          return false;
        await txn.delete("entry");
        return item.payload;
      });
      return accepted
        ? Response.json(accepted)
        : new Response(null, { status: 403 });
    }
    return new Response("", { status: 404 });
  }
  async alarm() {
    await this.state.storage.deleteAll();
  }
}

async function stateRequest(
  env,
  nonce,
  action,
  subject,
  binding,
  payload = {},
) {
  if (!/^[a-f0-9]{64}$/.test(nonce)) fail();
  const stub = env.OAUTH_STATES.get(env.OAUTH_STATES.idFromName(nonce));
  const r = await stub.fetch("https://state.invalid/" + action, {
    method: "POST",
    body: JSON.stringify({ subject, binding, payload }),
  });
  if (!r.ok) fail();
  return action === "consume" ? await r.json() : undefined;
}

// Dependency injection is for offline tests; exported handler always uses real verification.
export async function handle(
  request,
  env,
  deps = { fetcher: (...args) => fetch(...args) },
) {
  const diagnostic = { stage: "setup" };
  try {
    const cfg = config(env);
    const url = new URL(request.url);
    if (url.origin !== cfg.origin) fail();
    if (request.method === "GET" && url.pathname === "/login/callback")
      return await loginCallback(
        request,
        env,
        cfg,
        url,
        deps.fetcher,
        diagnostic,
      );
    if (request.method === "POST" && ["/login", "/login-primary-ready"].includes(url.pathname)) {
      if (url.search) fail();
      diagnostic.stage = "github-origin";
      if (request.headers.get("Origin") !== cfg.origin) fail();
      const nonce = random(),
        binding = random(),
        verifier = random();
      diagnostic.stage = "github-state-issue";
      await stateRequest(
        env,
        nonce,
        "issue",
        "github-login",
        await digest(binding),
        { verifier, ...(url.pathname === "/login-primary-ready" ? { return_path: "/primary-ready" } : {}) },
      );
      const hash = await crypto.subtle.digest(
        "SHA-256",
        new TextEncoder().encode(verifier),
      );
      const challenge = btoa(String.fromCharCode(...new Uint8Array(hash)))
        .replaceAll("+", "-")
        .replaceAll("/", "_")
        .replace(/=+$/, "");
      const target = new URL("https://github.com/login/oauth/authorize");
      target.search = new URLSearchParams({
        client_id: env.GITHUB_LOGIN_CLIENT_ID,
        redirect_uri: cfg.loginRedirect,
        scope: "",
        state: nonce,
        code_challenge: challenge,
        code_challenge_method: "S256",
        allow_signup: "false",
        prompt: "select_account",
      });
      return page("", 303, {
        location: target.href,
        "set-cookie": cookieHeader(LOGIN_COOKIE, binding),
      });
    }
    diagnostic.stage = "geni-session";
    let subject;
    try {
      subject = await identity(request, env, cfg);
    } catch {
      if (request.method !== "GET" || !["/", "/primary-ready"].includes(url.pathname) || url.search)
        fail();
      return page(
        url.pathname === "/primary-ready"
          ? '<meta name="viewport" content="width=device-width, initial-scale=1"><main><h1>Primary connection for tool runs</h1><p>Requested mode: PRIMARY UPLOAD-READY. This page does not offer storage-only or secondary connections.</p><p>First sign in to GitHub with the approved account. After sign-in, you will return to this same mode and review it before Geni opens.</p><form method="post" action="/login-primary-ready"><button>Sign in with GitHub for primary-ready setup</button></form><p>No Geni authorization starts on this page. No profiles are created or changed.</p></main>'
          : '<h1>Identity check</h1><p>Sign in at GitHub using the approved account. No password or 2FA is collected here.</p><form method="post" action="/login"><button>Sign in with GitHub</button></form>',
        200,
        {
          "set-cookie": cookieHeader(SESSION_COOKIE, "", 0),
          "referrer-policy": "strict-origin",
        },
      );
    }
    if (request.method === "GET" && url.pathname === "/primary-ready" && !url.search) {
      if (env.PRIMARY_ALLOW_UPLOAD_READY !== "true" || env.DISCOVERY_ONLY === "true" || env.SECONDARY_ONLY === "true") fail();
      return page('<meta name="viewport" content="width=device-width, initial-scale=1"><main><h1>Confirm primary upload-ready connection</h1><p>Requested mode: PRIMARY UPLOAD-READY. Destination: PRIMARY.</p><p>This is not credential-storage-only setup. It enables the primary credential for separately approved tool runs. Upload and profile-change approval remain separate.</p><p>Confirm that Geni is signed in to the intended account. The next button opens Geni authorization. A completed callback will identify this requested mode; a separate consumer check must confirm the current stored state.</p><form method="post" action="/start-ready"><button>Confirm PRIMARY UPLOAD-READY and continue to Geni</button></form><p>No storage-only or secondary option is available on this page. To cancel, close it.</p></main>', 200, { "referrer-policy": "strict-origin" });
    }
    if (request.method === "GET" && url.pathname === "/" && !url.search) {
      if (env.DISCOVERY_ONLY === "true") return page(
        '<h1>Discover account identity only</h1><p>No connection is saved. No tree changes. Confirm the intended Geni account in your browser before proceeding.</p><form method="post" action="/discover/start"><button>Discover current Geni account</button></form>',
        200, { "referrer-policy": "strict-origin" });
      if (env.SECONDARY_ONLY === "true") return page(
        '<h1>Connect isolated secondary only</h1><p>Primary connection is disabled. Credential storage only, no upload or profile creation. Merge status may remain unknown.</p><form method="post" action="/connections/secondary/start"><button>Connect secondary (isolated)</button></form>',
        200, { "referrer-policy": "strict-origin" });
      return page(
        '<h1>Choose connection</h1><p>Confirm the intended Geni account in your own browser. Each fixed destination is separate. No automatic account detection.</p><form method="post" action="/start"><button>Connect primary</button></form><form method="post" action="/start-ready"><button>Connect primary and enable uploads</button></form><p>Enable uploads: the stored primary credential becomes usable by runs you dispatch yourself. Merge status may remain unknown. Choose "Connect primary" for credential storage only.</p><form method="post" action="/connections/secondary/start"><button>Connect secondary (isolated)</button></form><form method="post" action="/connections/tertiary/start"><button>Connect tertiary (isolated)</button></form>',
        200,
        { "referrer-policy": "strict-origin" },
      );
    }
    const selectedPath = url.pathname.match(/^\/connections\/([a-z]+)\/start$/);
    if (request.method === "POST" && (url.pathname === "/start" || url.pathname === "/start-ready" || selectedPath || url.pathname === "/discover/start")) {
      const discovery = url.pathname === "/discover/start";
      if (discovery !== (env.DISCOVERY_ONLY === "true")) fail();
      if (url.search) fail();
      const readyMode = url.pathname === "/start-ready";
      if (readyMode && env.PRIMARY_ALLOW_UPLOAD_READY !== "true") fail();
      const destination = discovery ? undefined : (url.pathname === "/start" || readyMode) ? "primary" : selectedPath[1];
      if (!discovery && (!Object.hasOwn(CONNECTIONS, destination) || (selectedPath && destination === "primary"))) fail();
      if (!discovery && env.SECONDARY_ONLY === "true" && destination !== "secondary") fail();
      const selected = CONNECTIONS[destination];
      if (!discovery && destination !== "primary" && !/^profile-[0-9]{1,30}$/.test(env[selected.expectedOwner] || "")) fail();
      diagnostic.stage = "geni-origin";
      if (request.headers.get("Origin") !== cfg.origin) fail();
      const nonce = random();
      const cookie = random();
      diagnostic.stage = "geni-state-issue";
      await stateRequest(env, nonce, "issue", subject, await digest(cookie), discovery ? { purpose: "discover" } : { purpose: "connect", destination, ...(readyMode ? { mode: "ready" } : {}) });
      const target = new URL(GENI + "authorize");
      target.search = new URLSearchParams({
        client_id: env.GENI_CLIENT_ID,
        response_type: "code",
        redirect_uri: cfg.redirect,
        state: nonce,
      });
      const userAgent = request.headers.get("User-Agent") || "";
      if (/Mobi|Android|iPhone|iPad|iPod/i.test(userAgent)) {
        target.searchParams.set("display", "mobile");
      }
      const started = page("", 303, {
        location: target.href,
        "set-cookie": cookieHeader(COOKIE, cookie),
      });
      started.headers.append("set-cookie", cookieHeader(RECEIPT_COOKIE, "", 0));
      return started;
    }
    if (request.method === "GET" && url.pathname === "/callback") {
      diagnostic.stage = "geni-parameters";
      const cookies = (request.headers.get("Cookie") || "")
        .split(";")
        .map((x) => x.trim())
        .filter((x) => x.startsWith(COOKIE + "="));
      if (
        cookies.length !== 1 ||
        url.searchParams.getAll("state").length !== 1 ||
        url.searchParams.getAll("code").length !== 1 ||
        url.searchParams.has("error") ||
        url.searchParams.has("status") ||
        [...url.searchParams.keys()].some((key) => !["code", "state", "expires_in", "scope"].includes(key))
      )
        fail();
      const cookie = cookies[0].slice(COOKIE.length + 1);
      if (!/^[a-f0-9]{64}$/.test(cookie)) fail();
      const code = credential(url.searchParams.get("code"));
      diagnostic.stage = "geni-state";
      const saved = await stateRequest(
        env,
        url.searchParams.get("state"),
        "consume",
        subject,
        await digest(cookie),
      );
      if (!saved || !["connect", "discover"].includes(saved.purpose)) fail();
      if (saved.mode !== undefined && saved.mode !== "ready") fail();
      const readyMode = saved.mode === "ready";
      if (readyMode && (saved.purpose !== "connect" || saved.destination !== "primary" || env.PRIMARY_ALLOW_UPLOAD_READY !== "true")) fail();
      const discovery = saved.purpose === "discover";
      if (discovery !== (env.DISCOVERY_ONLY === "true")) fail();
      if (discovery ? saved.destination !== undefined : !Object.hasOwn(CONNECTIONS, saved.destination)) fail();
      // Destination comes only from consumed server state, never callback input.
      if (url.searchParams.has("destination") || url.searchParams.has("connection")) fail();
      if (!discovery && env.SECONDARY_ONLY === "true" && saved.destination !== "secondary") fail();
      const selected = CONNECTIONS[saved.destination];
      diagnostic.stage = "geni-exchange";
      const token = await responseJson(
        await deps.fetcher(GENI + "request_token", {
          method: "POST",
          redirect: "manual",
          headers: {
            "Content-Type": "application/x-www-form-urlencoded",
            Accept: "application/json",
          },
          body: new URLSearchParams({
            client_id: env.GENI_CLIENT_ID,
            client_secret: env.GENI_APP_SECRET,
            redirect_uri: cfg.redirect,
            code,
            grant_type: "authorization_code",
          }),
        }),
      );
      diagnostic.stage = "geni-token-shape";
      credential(token.access_token);
      credential(token.refresh_token);
      if (!Number.isSafeInteger(token.expires_in) || token.expires_in <= 0)
        fail();
      if (discovery) {
        diagnostic.stage = "discovery-owner-transport";
        const response = await deps.fetcher(
          "https://www.geni.com/api/profile?fields=id,first_name,last_name,merge_pending,merged_into", {
            method: "GET", redirect: "manual",
            headers: { Authorization: "Bearer " + token.access_token, Accept: "application/json" },
          });
        diagnostic.stage = "discovery-owner-http";
        if (!response.ok) fail();
        diagnostic.stage = "discovery-owner-format";
        const raw = await response.text();
        if (raw.length > 65536) fail();
        const owner = JSON.parse(raw);
        if (!owner || typeof owner !== "object" || Array.isArray(owner)) fail();
        diagnostic.stage = "discovery-owner-provider";
        if (owner.error) fail();
        diagnostic.stage = "discovery-owner-id";
        if (typeof owner.id !== "string" || !/^profile-[0-9]{1,30}$/.test(owner.id)) fail();
        diagnostic.stage = "discovery-owner-merge-missing";
        const mergeUnknown = !Object.hasOwn(owner, "merge_pending");
        if (mergeUnknown && Object.hasOwn(owner, "merged_into")) fail();
        diagnostic.stage = "discovery-owner-merge-status";
        if (!mergeUnknown && owner.merge_pending !== false) fail();
        diagnostic.stage = "discovery-owner-merged";
        if (owner.merged_into !== undefined && owner.merged_into !== null) fail();
        diagnostic.stage = "discovery-owner-wrapper";
        if (owner.results !== undefined) fail();
        diagnostic.stage = "discovery-owner-name";
        if (typeof owner.first_name !== "string" || !owner.first_name.trim() || owner.first_name.length > 200 ||
            (owner.last_name !== undefined && (typeof owner.last_name !== "string" || owner.last_name.length > 200))) fail();
        return page("<h1>Identity discovered, not connected</h1><p>Verify this is the account you personally intended. This does not establish a stored connection or authorize a tree change.</p><p>Canonical ID: " +
          escapeHtml(owner.id) + "</p><p>Name: " + escapeHtml(owner.first_name + " " + (owner.last_name || "")) +
          "</p><p>" + (mergeUnknown ? "Warning: merge status not supplied by Geni (unknown). This is identity evidence only, not connection or upload readiness." : "Pending merge: false.") +
          "</p><p>No token saved. No token displayed.</p>", 200, {
            "set-cookie": cookieHeader(COOKIE, "", 0)
          });
      }
      let ownerAttestation;
      if (selected.expectedOwner && (saved.destination !== "primary" || env.PRIMARY_OWNER_NODE !== undefined)) {
        diagnostic.stage = "geni-owner";
        const expected = env[selected.expectedOwner];
        if (!/^profile-[0-9]{1,30}$/.test(expected || "")) fail();
        const owner = await responseJson(await deps.fetcher(
          "https://www.geni.com/api/profile?fields=id,merge_pending,merged_into", {
            method: "GET", redirect: "manual",
            headers: { Authorization: "Bearer " + token.access_token, Accept: "application/json" },
          }));
        const unknownAllowed = (saved.destination === "secondary" && env.SECONDARY_ALLOW_UNKNOWN_MERGE === "true" ||
            saved.destination === "primary" && env.PRIMARY_ALLOW_UNKNOWN_MERGE === "true") &&
          !Object.hasOwn(owner, "merge_pending") && !Object.hasOwn(owner, "merged_into");
        if (owner.id !== expected || (!unknownAllowed && owner.merge_pending !== false) ||
            (owner.merged_into !== undefined && owner.merged_into !== null) ||
            owner.results !== undefined) fail();
        if (saved.destination === "secondary" || readyMode ||
            (saved.destination === "primary" &&
              (env.PRIMARY_ALLOW_UNKNOWN_MERGE === "true" || env.PRIMARY_ALLOW_UPLOAD_READY === "true"))) ownerAttestation = {
          owner_node: expected,
          merge_status: unknownAllowed ? "unknown" : "explicit_false",
          observed_at: new Date().toISOString(),
          policy_version: readyMode ? "pinned-primary-upload-ready-v1"
            : saved.destination === "primary" ? "pinned-primary-custody-v1" : "pinned-secondary-custody-v1",
          credential_storage_only: !readyMode,
          upload_ready: readyMode,
        };
      }
      const bundle = {
        schema: 1,
        ...(ownerAttestation ? { owner_attestation: ownerAttestation } : {}),
        client_id: env.GENI_CLIENT_ID,
        client_secret: env.GENI_APP_SECRET,
        redirect_uri: cfg.redirect,
        refresh_token: token.refresh_token,
        pending_access_token: token.access_token,
        pending_expires_at: Math.floor(Date.now() / 1000) + token.expires_in,
      };
      await writeSecret(
        selected.bundle,
        JSON.stringify(bundle),
        env,
        deps.fetcher,
        diagnostic,
        "writer-bundle",
      );
      await writeSecret(
        selected.access,
        token.access_token,
        env,
        deps.fetcher,
        diagnostic,
        "writer-access",
      );
      delete bundle.pending_access_token;
      delete bundle.pending_expires_at;
      await writeSecret(
        selected.bundle,
        JSON.stringify(bundle),
        env,
        deps.fetcher,
        diagnostic,
        "writer-finalize",
      );
      // Only after pending bundle, access token and finalized bundle PUT acceptance.
      const receipt = await completionReceipt(env, cfg, subject, saved.destination,
        readyMode ? "ready" : "custody", await digest(url.searchParams.get("state")));
      const completed = page("", 303, {
        location: cfg.origin + "/complete",
        "set-cookie": cookieHeader(COOKIE, "", 0),
      });
      completed.headers.append("set-cookie", cookieHeader(RECEIPT_COOKIE, receipt));
      return completed;
    }
    if (request.method === "GET" && url.pathname === "/complete" && !url.search && env.DISCOVERY_ONLY !== "true")
      return await completionPage(request, env, cfg, subject);
    return page("Not found", 404);
  } catch {
    return page(
      "Stopped. No credentials displayed. Check setup; do not share the address or retry blindly. Stage: " +
        (STAGES.has(diagnostic.stage) ? diagnostic.stage : "setup") +
        ".",
      400,
      { "set-cookie": cookieHeader(RECEIPT_COOKIE, "", 0) },
    );
  }
}
export default { fetch: (request, env) => handle(request, env) };
