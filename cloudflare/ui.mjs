const files = new Map([
  ['/opportunities.html', ['opportunities.html', 'text/html; charset=utf-8']],
  ['/opportunities.css', ['opportunities.css', 'text/css; charset=utf-8']],
  ['/opportunities.js', ['opportunities.js', 'text/javascript; charset=utf-8']],
  ['/opportunities-demo.js', ['opportunities-demo.js', 'text/javascript; charset=utf-8']],
  ['/assortment.js', ['assortment.js', 'text/javascript; charset=utf-8']],
  ['/journey.js', ['journey.js', 'text/javascript; charset=utf-8']],
  ['/review.js', ['review.js', 'text/javascript; charset=utf-8']],
  ['/explorer.js', ['explorer.js', 'text/javascript; charset=utf-8']],
  ['/search-opportunities.js', ['search-opportunities.js', 'text/javascript; charset=utf-8']],
  ['/', ['index.html', 'text/html; charset=utf-8']],
  ['/index.html', ['index.html', 'text/html; charset=utf-8']],
  ['/app.js', ['app.js', 'text/javascript; charset=utf-8']],
  ['/growth.js', ['growth.js', 'text/javascript; charset=utf-8']],
  ['/style.css', ['style.css', 'text/css; charset=utf-8']],
]);

// The caller authenticates Access before looking up any private UI object.
export async function serveUI(request, env) {
  if (!env.UI_ASSETS_PREFIX || !['GET', 'HEAD'].includes(request.method)) return null;
  const file = files.get(new URL(request.url).pathname);
  if (!file) return null;
  if (!/^[a-f0-9]{16}$/.test(env.UI_VERSION || '') || env.UI_ASSETS_PREFIX !== `ui/${env.UI_VERSION}`) {
    return Response.json({ error: 'Interface version is not configured' }, { status: 503 });
  }
  try {
    const object = await env.ORRERY_STATE.get(`${env.UI_ASSETS_PREFIX}/${file[0]}`);
    if (!object || !Number.isSafeInteger(object.size) || object.size <= 0 || object.size > 2 * 1024 * 1024) {
      throw new Error('Interface asset unavailable');
    }
    const body = request.method === 'HEAD' ? null : file[0] === 'index.html'
      ? (await object.text()).replaceAll('__ORRERY_UI_VERSION__', env.UI_VERSION)
      : object.body;
    return new Response(body, { headers: {
      'Content-Type': file[1], 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
      'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    } });
  } catch {
    return Response.json({ error: 'Interface assets unavailable; retry shortly' }, { status: 503, headers: { 'Cache-Control': 'no-store' } });
  }
}
