// Real Chrome form-navigation regression. Synthetic credentials, loopback only.
import test from "node:test";
import assert from "node:assert/strict";
import https from "node:https";
import { spawn, spawnSync } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { once } from "node:events";
import { SignJWT } from "jose";
import { handle, OneTimeState } from "./worker.mjs";
import { waitForChrome } from "./chrome-ready.mjs";
import { navigateAndWaitForLoad } from "./cdp-load.mjs";

test(
  "Chrome form POST preserves exact Origin on query-free landing",
  { timeout: 120000 },
  async () => {
    const dir = await mkdtemp(join(tmpdir(), "zz-oauth-browser-"));
    let chrome, ws, server;
    try {
      const cert = spawnSync(
        "openssl",
        [
          "req",
          "-x509",
          "-newkey",
          "rsa:2048",
          "-nodes",
          "-keyout",
          join(dir, "key"),
          "-out",
          join(dir, "cert"),
          "-subj",
          "/CN=localhost",
          "-days",
          "1",
        ],
        { stdio: "ignore" },
      );
      assert.equal(cert.status, 0);
      const entries = new Map();
      const storage = {
        get: async (k) => entries.get(k),
        put: async (k, v) => entries.set(k, v),
        delete: async (k) => entries.delete(k),
        setAlarm: async () => {},
        transaction: async (fn) => fn(storage),
      };
      const one = new OneTimeState({ storage });
      let origin, observed, resolvePost;
      const posted = new Promise((r) => (resolvePost = r));
      server = https.createServer(
        {
          key: await readFile(join(dir, "key")),
          cert: await readFile(join(dir, "cert")),
        },
        async (req, res) => {
          try {
            const env = {
              CALLBACK_ORIGIN: origin,
              ALLOWED_GITHUB_ID: "12345",
              GITHUB_LOGIN_CLIENT_ID: "ZZLOGINCLIENT",
              GITHUB_LOGIN_CLIENT_SECRET: "ZZLOGINSECRET",
              SESSION_SIGNING_KEY: "a".repeat(64),
              GENI_CLIENT_ID: "ZZCLIENT",
              GENI_APP_SECRET: "ZZSECRET",
              GITHUB_WRITER: "ZZWRITER",
              OAUTH_STATES: {
                idFromName: (x) => x,
                get: () => ({ fetch: (u, o) => one.fetch(new Request(u, o)) }),
              },
            };
            const out = await handle(
              new Request(origin + req.url, {
                method: req.method,
                headers: req.headers,
              }),
              env,
              { fetcher: () => assert.fail("external request forbidden") },
            );
            if (req.method === "POST") {
              observed = {
                origin: req.headers.origin,
                referer: req.headers.referer,
                status: out.status,
                location: out.headers.get("location"),
              };
              // Never follow OAuth redirect. Capture it and stop on loopback.
              res.writeHead(200, { "Content-Type": "text/plain" });
              res.end("ZZSTOP");
              resolvePost();
            } else {
              res.writeHead(out.status, Object.fromEntries(out.headers));
              res.end(await out.text());
            }
          } catch (e) {
            res.writeHead(500);
            res.end("ZZERROR");
            resolvePost?.();
          }
        },
      );
      await new Promise((r) => server.listen(0, "127.0.0.1", r));
      origin = "https://127.0.0.1:" + server.address().port;
      chrome = spawn(
        process.env.CHROME_BIN || "google-chrome",
        [
          "--headless=new",
          "--no-sandbox",
          "--disable-gpu",
          "--disable-background-networking",
          "--ignore-certificate-errors",
          "--remote-debugging-port=0",
          "--remote-debugging-address=127.0.0.1",
          "--user-data-dir=" + dir,
          "about:blank",
        ],
        { stdio: ["ignore", "ignore", "pipe"] },
      );
      let chromeError = "";
      chrome.on("error", (e) => {
        chromeError += e.message;
      });
      chrome.stderr.on("data", (x) => {
        chromeError = (chromeError + x).slice(-4096);
      });
      const ready = await waitForChrome({
        readPort: () => readFile(join(dir, "DevToolsActivePort"), "utf8"),
        exited: () => chrome.exitCode !== null || chromeError.includes("ENOENT"),
        probe: async (port, budget) => {
          const response = await fetch("http://127.0.0.1:" + port + "/json/list", {
            signal: AbortSignal.timeout(Math.max(1, Math.floor(budget))),
          });
          assert.equal(response.status, 200);
          return response.json();
        },
        sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
        now: () => performance.now(),
        diagnostics: () => "exit=" + chrome.exitCode + "; stderr=" + chromeError,
      });
      ws = new WebSocket(ready.page.webSocketDebuggerUrl);
      await new Promise((r) => ws.addEventListener("open", r, { once: true }));
      let seq = 0;
      const pending = new Map();
      ws.addEventListener("message", (e) => {
        const m = JSON.parse(e.data);
        if (m.id) {
          const p = pending.get(m.id);
          pending.delete(m.id);
          m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result);
        }
      });
      const cdp = (method, params = {}) =>
        new Promise((resolve, reject) => {
          const id = ++seq;
          pending.set(id, { resolve, reject });
          ws.send(JSON.stringify({ id, method, params }));
        });
      await cdp("Page.enable");
      await cdp("Page.setLifecycleEventsEnabled", { enabled: true });
      await navigateAndWaitForLoad(ws, cdp, origin + "/");
      await cdp("Runtime.evaluate", {
        expression: 'document.querySelector("form").requestSubmit()',
        userGesture: true,
      });
      await posted;
      assert.equal(observed.origin, origin);
      assert.equal(observed.referer, origin + "/");
      assert.equal(observed.status, 303);
      assert.equal(new URL(observed.location).origin, "https://github.com");
      assert.equal(entries.size, 1);
      await navigateAndWaitForLoad(
        ws,
        cdp,
        origin + "/login/callback?code=ZZSENSITIVE&state=" + "a".repeat(64),
      );
      const rendered = await cdp("Runtime.evaluate", {
        expression: "document.body.innerText",
      });
      assert.match(rendered.result.value, /Stage: github-cookie\./);
      assert.doesNotMatch(rendered.result.value, /ZZSENSITIVE|state=|https:/);
    } finally {
      ws?.close();
      if (chrome && chrome.exitCode === null) {
        const exited = once(chrome, "exit");
        chrome.kill("SIGKILL");
        await exited;
      }
      if (server)
        await new Promise((r) => {
          server.closeAllConnections();
          server.close(r);
        });
      await rm(dir, {
        recursive: true,
        force: true,
        maxRetries: 5,
        retryDelay: 100,
      });
    }
  },
);

test(
  "Chrome dedicated ready confirmation submits only ready path and retains mode",
  { timeout: 120000 },
  async () => {
    const dir = await mkdtemp(join(tmpdir(), "zz-oauth-browser-"));
    let chrome, ws, server;
    try {
      const cert = spawnSync(
        "openssl",
        [
          "req",
          "-x509",
          "-newkey",
          "rsa:2048",
          "-nodes",
          "-keyout",
          join(dir, "key"),
          "-out",
          join(dir, "cert"),
          "-subj",
          "/CN=localhost",
          "-days",
          "1",
        ],
        { stdio: "ignore" },
      );
      assert.equal(cert.status, 0);
      const entries = new Map();
      const storage = {
        get: async (k) => entries.get(k),
        put: async (k, v) => entries.set(k, v),
        delete: async (k) => entries.delete(k),
        setAlarm: async () => {},
        transaction: async (fn) => fn(storage),
      };
      const one = new OneTimeState({ storage });
      let origin, observed, resolvePost;
      const posted = new Promise((r) => (resolvePost = r));
      server = https.createServer(
        {
          key: await readFile(join(dir, "key")),
          cert: await readFile(join(dir, "cert")),
        },
        async (req, res) => {
          try {
            const env = {
              CALLBACK_ORIGIN: origin,
              ALLOWED_GITHUB_ID: "12345",
              GITHUB_LOGIN_CLIENT_ID: "ZZLOGINCLIENT",
              GITHUB_LOGIN_CLIENT_SECRET: "ZZLOGINSECRET",
              SESSION_SIGNING_KEY: "a".repeat(64),
              GENI_CLIENT_ID: "ZZCLIENT",
              GENI_APP_SECRET: "ZZSECRET",
              GITHUB_WRITER: "ZZWRITER",
              PRIMARY_OWNER_NODE: "profile-990001",
              PRIMARY_ALLOW_UPLOAD_READY: "true",
              OAUTH_STATES: {
                idFromName: (x) => x,
                get: () => ({ fetch: (u, o) => one.fetch(new Request(u, o)) }),
              },
            };
            const out = await handle(
              new Request(origin + req.url, {
                method: req.method,
                headers: req.headers,
              }),
              env,
              { fetcher: () => assert.fail("external request forbidden") },
            );
            if (req.method === "POST") {
              observed = {
                path: req.url,
                origin: req.headers.origin,
                referer: req.headers.referer,
                status: out.status,
                location: out.headers.get("location"),
              };
              // Never follow OAuth redirect. Capture it and stop on loopback.
              res.writeHead(200, { "Content-Type": "text/plain" });
              res.end("ZZSTOP");
              resolvePost();
            } else {
              res.writeHead(out.status, Object.fromEntries(out.headers));
              res.end(await out.text());
            }
          } catch (e) {
            res.writeHead(500);
            res.end("ZZERROR");
            resolvePost?.();
          }
        },
      );
      await new Promise((r) => server.listen(0, "127.0.0.1", r));
      origin = "https://127.0.0.1:" + server.address().port;
      chrome = spawn(
        process.env.CHROME_BIN || "google-chrome",
        [
          "--headless=new",
          "--no-sandbox",
          "--disable-gpu",
          "--disable-background-networking",
          "--ignore-certificate-errors",
          "--remote-debugging-port=0",
          "--remote-debugging-address=127.0.0.1",
          "--user-data-dir=" + dir,
          "about:blank",
        ],
        { stdio: ["ignore", "ignore", "pipe"] },
      );
      let chromeError = "";
      chrome.on("error", (e) => {
        chromeError += e.message;
      });
      chrome.stderr.on("data", (x) => {
        chromeError = (chromeError + x).slice(-4096);
      });
      const ready = await waitForChrome({
        readPort: () => readFile(join(dir, "DevToolsActivePort"), "utf8"),
        exited: () => chrome.exitCode !== null || chromeError.includes("ENOENT"),
        probe: async (port, budget) => {
          const response = await fetch("http://127.0.0.1:" + port + "/json/list", {
            signal: AbortSignal.timeout(Math.max(1, Math.floor(budget))),
          });
          assert.equal(response.status, 200);
          return response.json();
        },
        sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
        now: () => performance.now(),
        diagnostics: () => "exit=" + chrome.exitCode + "; stderr=" + chromeError,
      });
      ws = new WebSocket(ready.page.webSocketDebuggerUrl);
      await new Promise((r) => ws.addEventListener("open", r, { once: true }));
      let seq = 0;
      const pending = new Map();
      ws.addEventListener("message", (e) => {
        const m = JSON.parse(e.data);
        if (m.id) {
          const p = pending.get(m.id);
          pending.delete(m.id);
          m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result);
        }
      });
      const cdp = (method, params = {}) =>
        new Promise((resolve, reject) => {
          const id = ++seq;
          pending.set(id, { resolve, reject });
          ws.send(JSON.stringify({ id, method, params }));
        });
      await cdp("Page.enable");
      await cdp("Page.setLifecycleEventsEnabled", { enabled: true });
      const token=await new SignJWT({}).setProtectedHeader({alg:"HS256"}).setSubject("12345").setIssuer(origin).setAudience("bootstrap-session").setJti("a".repeat(64)).setIssuedAt().setExpirationTime("5m").sign(new TextEncoder().encode("a".repeat(64)));
      await cdp("Network.setCookie",{name:"__Host-bootstrap-session",value:token,url:origin,path:"/",secure:true,httpOnly:true,sameSite:"Lax"});
      await navigateAndWaitForLoad(ws, cdp, origin + "/primary-ready");
      const form=await cdp("Runtime.evaluate",{expression:`JSON.stringify(Array.from(document.forms).map(f=>f.getAttribute("action")))`});
      assert.equal(form.result.value,JSON.stringify(["/start-ready"]));
      if(process.env.READY_PREVIEW_PATH){const shot=await cdp("Page.captureScreenshot",{format:"png",captureBeyondViewport:true});await (await import("node:fs/promises")).writeFile(process.env.READY_PREVIEW_PATH,Buffer.from(shot.data,"base64"));}
      await cdp("Runtime.evaluate", {
        expression: 'document.querySelector("form").requestSubmit()',
        userGesture: true,
      });
      await posted;
      assert.equal(observed.origin, origin);
      assert.equal(observed.referer, origin + "/");
      assert.equal(observed.path,"/start-ready");
      assert.equal(observed.status, 303);
      assert.equal(new URL(observed.location).origin, "https://www.geni.com");
      assert.equal(entries.size, 1);
      assert.equal(entries.get("entry").payload.mode,"ready");
      assert.equal(entries.get("entry").payload.destination,"primary");
    } finally {
      ws?.close();
      if (chrome && chrome.exitCode === null) {
        const exited = once(chrome, "exit");
        chrome.kill("SIGKILL");
        await exited;
      }
      if (server)
        await new Promise((r) => {
          server.closeAllConnections();
          server.close(r);
        });
      await rm(dir, {
        recursive: true,
        force: true,
        maxRetries: 5,
        retryDelay: 100,
      });
    }
  },
);

test(
  "Chrome fresh identity roundtrip returns to explicit ready confirmation and submits ready",
  { timeout: 120000 },
  async () => {
    const dir = await mkdtemp(join(tmpdir(), "zz-oauth-browser-"));
    let chrome, ws, server;
    try {
      const cert = spawnSync(
        "openssl",
        [
          "req",
          "-x509",
          "-newkey",
          "rsa:2048",
          "-nodes",
          "-keyout",
          join(dir, "key"),
          "-out",
          join(dir, "cert"),
          "-subj",
          "/CN=localhost",
          "-days",
          "1",
        ],
        { stdio: "ignore" },
      );
      assert.equal(cert.status, 0);
      const entries = new Map();
      const storage = {
        get: async (k) => entries.get(k),
        put: async (k, v) => entries.set(k, v),
        delete: async (k) => entries.delete(k),
        setAlarm: async () => {},
        transaction: async (fn) => fn(storage),
      };
      const one = new OneTimeState({ storage });
      let origin, observed, resolvePost, resolveIdentity;
      const identityReturned=new Promise(r=>resolveIdentity=r);
      const posted = new Promise((r) => (resolvePost = r));
      server = https.createServer(
        {
          key: await readFile(join(dir, "key")),
          cert: await readFile(join(dir, "cert")),
        },
        async (req, res) => {
          try {
            const env = {
              CALLBACK_ORIGIN: origin,
              ALLOWED_GITHUB_ID: "12345",
              GITHUB_LOGIN_CLIENT_ID: "ZZLOGINCLIENT",
              GITHUB_LOGIN_CLIENT_SECRET: "ZZLOGINSECRET",
              SESSION_SIGNING_KEY: "a".repeat(64),
              GENI_CLIENT_ID: "ZZCLIENT",
              GENI_APP_SECRET: "ZZSECRET",
              GITHUB_WRITER: "ZZWRITER",
              PRIMARY_OWNER_NODE: "profile-990001",
              PRIMARY_ALLOW_UPLOAD_READY: "true",
              OAUTH_STATES: {
                idFromName: (x) => x,
                get: () => ({ fetch: (u, o) => one.fetch(new Request(u, o)) }),
              },
            };
            const out = await handle(
              new Request(origin + req.url, {
                method: req.method,
                headers: req.headers,
              }),
              env,
              { fetcher: async(u,o)=>{
                if(u==="https://github.com/login/oauth/access_token") return Response.json({access_token:"ZZLOGINTOKEN",scope:"",token_type:"bearer"});
                if(u==="https://api.github.com/user") return Response.json({id:12345,type:"User"});
                if(u==="https://api.github.com/applications/ZZLOGINCLIENT/token" && o.method==="DELETE") return new Response(null,{status:204});
                assert.fail("external request forbidden");
              } },
            );
            if(req.url==="/login-primary-ready") {
              assert.equal(out.status,303);const target=new URL(out.headers.get("location"));assert.equal(target.origin,"https://github.com");
              res.writeHead(303,{"Location":origin+"/login/callback?code=ZZCODE&state="+target.searchParams.get("state"),"Set-Cookie":out.headers.getSetCookie()});res.end();return;
            }
            if(req.url.startsWith("/login/callback")) {
              assert.equal(out.headers.get("location"),origin+"/primary-ready");
              res.writeHead(out.status,{"Location":out.headers.get("location"),"Set-Cookie":out.headers.getSetCookie()});res.end();return;
            }
            if(req.url==="/primary-ready" && (req.headers.cookie||"").includes("__Host-bootstrap-session=")) resolveIdentity();
            if (req.method === "POST") {
              observed = {
                path: req.url,
                origin: req.headers.origin,
                referer: req.headers.referer,
                status: out.status,
                location: out.headers.get("location"),
              };
              // Never follow OAuth redirect. Capture it and stop on loopback.
              res.writeHead(200, { "Content-Type": "text/plain" });
              res.end("ZZSTOP");
              resolvePost();
            } else {
              res.writeHead(out.status, Object.fromEntries(out.headers));
              res.end(await out.text());
            }
          } catch (e) {
            res.writeHead(500);
            res.end("ZZERROR");
            resolvePost?.();
          }
        },
      );
      await new Promise((r) => server.listen(0, "127.0.0.1", r));
      origin = "https://127.0.0.1:" + server.address().port;
      chrome = spawn(
        process.env.CHROME_BIN || "google-chrome",
        [
          "--headless=new",
          "--no-sandbox",
          "--disable-gpu",
          "--disable-background-networking",
          "--ignore-certificate-errors",
          "--remote-debugging-port=0",
          "--remote-debugging-address=127.0.0.1",
          "--user-data-dir=" + dir,
          "about:blank",
        ],
        { stdio: ["ignore", "ignore", "pipe"] },
      );
      let chromeError = "";
      chrome.on("error", (e) => {
        chromeError += e.message;
      });
      chrome.stderr.on("data", (x) => {
        chromeError = (chromeError + x).slice(-4096);
      });
      const ready = await waitForChrome({
        readPort: () => readFile(join(dir, "DevToolsActivePort"), "utf8"),
        exited: () => chrome.exitCode !== null || chromeError.includes("ENOENT"),
        probe: async (port, budget) => {
          const response = await fetch("http://127.0.0.1:" + port + "/json/list", {
            signal: AbortSignal.timeout(Math.max(1, Math.floor(budget))),
          });
          assert.equal(response.status, 200);
          return response.json();
        },
        sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
        now: () => performance.now(),
        diagnostics: () => "exit=" + chrome.exitCode + "; stderr=" + chromeError,
      });
      ws = new WebSocket(ready.page.webSocketDebuggerUrl);
      await new Promise((r) => ws.addEventListener("open", r, { once: true }));
      let seq = 0;
      const pending = new Map();
      ws.addEventListener("message", (e) => {
        const m = JSON.parse(e.data);
        if (m.id) {
          const p = pending.get(m.id);
          pending.delete(m.id);
          m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result);
        }
      });
      const cdp = (method, params = {}) =>
        new Promise((resolve, reject) => {
          const id = ++seq;
          pending.set(id, { resolve, reject });
          ws.send(JSON.stringify({ id, method, params }));
        });
      await cdp("Page.enable");
      await cdp("Page.setLifecycleEventsEnabled", { enabled: true });
      await navigateAndWaitForLoad(ws,cdp,origin+"/primary-ready");
      const first=await cdp("Runtime.evaluate",{expression:`document.forms[0].getAttribute("action")`});assert.equal(first.result.value,"/login-primary-ready");
      await cdp("Runtime.evaluate",{expression:'document.forms[0].requestSubmit()',userGesture:true});
      await identityReturned;
      await navigateAndWaitForLoad(ws,cdp,origin+"/primary-ready");
      const form=await cdp("Runtime.evaluate",{expression:`JSON.stringify(Array.from(document.forms).map(f=>f.getAttribute("action")))`});
      assert.equal(form.result.value,JSON.stringify(["/start-ready"]));
      if(process.env.READY_PREVIEW_PATH){const shot=await cdp("Page.captureScreenshot",{format:"png",captureBeyondViewport:true});await (await import("node:fs/promises")).writeFile(process.env.READY_PREVIEW_PATH,Buffer.from(shot.data,"base64"));}
      await cdp("Runtime.evaluate", {
        expression: 'document.querySelector("form").requestSubmit()',
        userGesture: true,
      });
      await posted;
      assert.equal(observed.origin, origin);
      assert.equal(observed.referer, origin + "/");
      assert.equal(observed.path,"/start-ready");
      assert.equal(observed.status, 303);
      assert.equal(new URL(observed.location).origin, "https://www.geni.com");
      assert.equal(entries.size, 1);
      assert.equal(entries.get("entry").payload.mode,"ready");
      assert.equal(entries.get("entry").payload.destination,"primary");
    } finally {
      ws?.close();
      if (chrome && chrome.exitCode === null) {
        const exited = once(chrome, "exit");
        chrome.kill("SIGKILL");
        await exited;
      }
      if (server)
        await new Promise((r) => {
          server.closeAllConnections();
          server.close(r);
        });
      await rm(dir, {
        recursive: true,
        force: true,
        maxRetries: 5,
        retryDelay: 100,
      });
    }
  },
);
