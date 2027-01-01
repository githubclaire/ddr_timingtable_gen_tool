/*
 * Browser-side backend bridge for the static (GitHub Pages) deployment.
 *
 * The existing templates/gui.html talks to relative /api/* endpoints.  When
 * window.DDR_STATIC_MODE is true (injected by deploy/build_pages.py), this
 * script loads Pyodide + the repository's pure-Python modules and satisfies
 * those fetch() calls locally in the browser.  No file leaves the customer's
 * machine and no server process is needed.
 */
(function () {
    if (!window.DDR_STATIC_MODE) return;

    var nativeFetch = window.fetch ? window.fetch.bind(window) : null;
    var pyodide = null;
    var readyResolve = null;
    var readyReject = null;
    var state = 'loading';
    var initError = null;
    var callQueue = Promise.resolve();

    var readyPromise = new Promise(function (resolve, reject) {
        readyResolve = resolve;
        readyReject = reject;
    });

    function jsonResponse(obj, status) {
        return new Response(JSON.stringify(obj), {
            status: status || 200,
            headers: {
                'Content-Type': 'application/json; charset=utf-8',
                'Cache-Control': 'no-store, max-age=0'
            }
        });
    }

    function banner() {
        var el = document.getElementById('browserModeBanner');
        if (el) return el;
        if (!document.body) return null;
        el = document.createElement('div');
        el.id = 'browserModeBanner';
        el.style.cssText = 'padding:9px 16px;font-size:13px;line-height:1.5;' +
            'border-bottom:1px solid var(--border);text-align:center;';
        document.body.insertBefore(el, document.body.firstChild);
        return el;
    }

    function setBanner(text, kind) {
        var el = banner();
        if (!el) return;
        if (kind === 'ok') {
            el.style.background = 'var(--success-bg)';
            el.style.color = 'var(--success)';
        } else if (kind === 'error') {
            el.style.background = 'var(--error-bg)';
            el.style.color = 'var(--error)';
        } else {
            el.style.background = 'var(--primary-light)';
            el.style.color = 'var(--primary)';
        }
        el.textContent = text;
    }

    function setBannerWhenReady(text, kind) {
        if (document.body) {
            setBanner(text, kind);
        } else {
            document.addEventListener('DOMContentLoaded', function () {
                setBanner(text, kind);
            });
        }
    }

    function loadScript(src) {
        return new Promise(function (resolve, reject) {
            var s = document.createElement('script');
            s.src = src;
            s.onload = function () { resolve(); };
            s.onerror = function () { reject(new Error('failed to load ' + src)); };
            document.head.appendChild(s);
        });
    }

    async function fetchBytes(url) {
        if (!nativeFetch) throw new Error('fetch is not available');
        var resp = await nativeFetch(url);
        if (!resp.ok) throw new Error('failed to fetch ' + url + ' (' + resp.status + ')');
        return new Uint8Array(await resp.arrayBuffer());
    }

    async function fetchText(url) {
        if (!nativeFetch) throw new Error('fetch is not available');
        var resp = await nativeFetch(url);
        if (!resp.ok) throw new Error('failed to fetch ' + url + ' (' + resp.status + ')');
        return await resp.text();
    }

    async function initBrowserEngine() {
        setBannerWhenReady('正在加载浏览器本地处理引擎 (Pyodide)，首次打开约需数秒，之后可离线处理...', 'info');
        if (typeof window.loadPyodide !== 'function') {
            await loadScript('./vendor/pyodide/pyodide.js');
        }
        if (typeof window.loadPyodide !== 'function') {
            throw new Error('Pyodide loader not found after loading vendor/pyodide/pyodide.js');
        }
        pyodide = await window.loadPyodide({
            indexURL: new URL('./vendor/pyodide/', window.location.href).href
        });
        try { pyodide.FS.mkdir('/py'); } catch (e) { /* already exists */ }
        try { pyodide.FS.mkdir('/tmp'); } catch (e) { /* already exists */ }
        var manifest = JSON.parse(await fetchText('./py/manifest.json'));
        if (!manifest || !Array.isArray(manifest.files)) {
            throw new Error('invalid py/manifest.json');
        }
        for (var i = 0; i < manifest.files.length; i++) {
            var name = manifest.files[i];
            var data = await fetchBytes('./py/' + encodeURIComponent(name));
            pyodide.FS.writeFile('/py/' + name, data);
        }
        await pyodide.runPythonAsync(
            "import sys, os\n" +
            "os.makedirs('/tmp', exist_ok=True)\n" +
            "sys.path.insert(0, '/py')\n" +
            "import web_browser_api\n"
        );
        state = 'ready';
        readyResolve();
        setBanner('浏览器本地模式：文件只在本机浏览器内解析/生成/替换，不会上传到服务器。', 'ok');
        try {
            window.dispatchEvent(new CustomEvent('ddr-browser-ready'));
        } catch (e) { /* ignore old browsers */ }
    }

    function waitReady() {
        if (state === 'ready') return Promise.resolve();
        if (state === 'failed') return Promise.reject(initError || new Error('browser engine failed'));
        return readyPromise;
    }

    async function callPython(method, body) {
        await waitReady();
        return new Promise(function (resolve, reject) {
            callQueue = callQueue.then(async function () {
                try {
                    pyodide.globals.set('__ddr_req', body || '{}');
                    await pyodide.runPythonAsync(
                        'import web_browser_api\n' +
                        '__ddr_resp = web_browser_api.' + method + '(__ddr_req)'
                    );
                    var resp = pyodide.globals.get('__ddr_resp');
                    pyodide.globals.delete('__ddr_req');
                    pyodide.globals.delete('__ddr_resp');
                    resolve(String(resp));
                } catch (e) {
                    reject(e);
                }
            }, function () {
                // Keep queue alive after a failure.
                callQueue = Promise.resolve();
                reject(new Error('browser engine queue failed'));
            });
        });
    }

    async function bodyText(init) {
        if (!init || init.body === undefined || init.body === null) return '{}';
        var body = init.body;
        if (typeof body === 'string') return body;
        if (typeof Blob !== 'undefined' && body instanceof Blob) return await body.text();
        if (typeof ArrayBuffer !== 'undefined' && body instanceof ArrayBuffer) {
            return new TextDecoder().decode(body);
        }
        if (typeof URLSearchParams !== 'undefined' && body instanceof URLSearchParams) {
            return body.toString();
        }
        return String(body);
    }

    function handleApi(method, init) {
        return bodyText(init).then(function (body) {
            return callPython(method, body);
        }).then(function (result) {
            return jsonResponse(JSON.parse(result), 200);
        }).catch(function (err) {
            var msg = (err && err.message) ? err.message : String(err);
            return jsonResponse({success: false, message: 'browser engine error: ' + msg}, 500);
        });
    }

    window.fetch = function (input, init) {
        var rawUrl = (typeof input === 'string') ? input : (input && input.url);
        var path = null;
        try {
            path = new URL(rawUrl, window.location.href).pathname;
        } catch (e) {
            path = rawUrl;
        }
        if (path === '/healthz') {
            return Promise.resolve(jsonResponse({
                status: 'ok',
                service: 'ddr-timing-table-gen-tool',
                mode: 'browser',
                public_mode: true,
                version: '2026-12-31'
            }));
        }
        if (path === '/api/config') {
            return waitReady().then(function () {
                return callPython('config', '{}');
            }).then(function (result) {
                return jsonResponse(JSON.parse(result));
            }).catch(function (err) {
                return jsonResponse({
                    success: false,
                    mode: 'browser',
                    message: String(err && err.message ? err.message : err)
                });
            });
        }
        if (path === '/api/analyze-upload') return handleApi('analyze_upload', init);
        if (path === '/api/replace-upload') return handleApi('replace_upload', init);
        if (path === '/api/generate') return handleApi('generate', init);
        if (path === '/preview-cmd') return handleApi('preview_cmd', init);
        if (path === '/analyze' || path === '/browse' || path === '/save-json' ||
                path === '/load-json-path' || path === '/generate' ||
                path === '/replace-timing') {
            return Promise.resolve(jsonResponse({
                success: false,
                message: 'filesystem path API is disabled in static browser mode; use single-binary upload in the UI'
            }, 403));
        }
        if (nativeFetch) return nativeFetch(input, init);
        return Promise.reject(new Error('fetch is not available'));
    };

    window.ddrBrowser = {
        get state() { return state; },
        get ready() { return readyPromise; },
        get error() { return initError; },
        call: callPython
    };

    initBrowserEngine().catch(function (err) {
        state = 'failed';
        initError = err;
        readyReject(err);
        setBannerWhenReady(
            '浏览器本地处理引擎加载失败：' + (err && err.message ? err.message : String(err)) +
            '（请刷新页面重试；如仍失败请检查网络/Pyodide 资源）', 'error');
        if (window.console) console.error(err);
    });
})();
