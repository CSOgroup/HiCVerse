/**
 * HiGlass and its peer dependencies, loaded on first use instead of from index.html.
 *
 * They used to be four render-blocking <script> tags in index.html, so every visitor on every
 * page (Home included) waited for ~5 MB of third-party JavaScript (hglib.js alone is 4.7 MB
 * unminified-equivalent, ~810 kB transferred) to download and parse before the app could start,
 * although only the HiGlass viewer uses it.
 *
 * Same exact versions and Subresource Integrity hashes as before (see the history of
 * src/index.html for why they are pinned): the browser refuses any byte that does not match.
 * Order matters (React before ReactDOM, both and pixi before hglib), so the scripts are
 * appended one after another. The promise is shared: concurrent viewers wait for one load, and
 * a failed load is retried on the next mount instead of being cached as a failure.
 *
 * Regenerate a hash with:  curl -sL <url> | openssl dgst -sha384 -binary | openssl base64 -A
 */
const HIGLASS_SCRIPTS: { src: string; integrity: string }[] = [
  { src: 'https://unpkg.com/react@16.14.0/umd/react.production.min.js',
    integrity: 'sha384-N7y5SSAooNlIfb9H750GR82ufkn1JXJFaCjg8pmt+OZuKcZoTvTGfog4d4taG/cF' },
  { src: 'https://unpkg.com/react-dom@16.14.0/umd/react-dom.production.min.js',
    integrity: 'sha384-j7WmMv3OO6n8pZRATOsaMVEdZcHpoaTBIika/l92YM2AkEex72QunlTQlgmu+pI8' },
  { src: 'https://unpkg.com/pixi.js@5.3.12/dist/pixi.min.js',
    integrity: 'sha384-UCCLyLqrZUWoOXfLq7szPwkC8XlfDS5J8qO01dZYyaTiOpUN3fxR7ty8BaJ+LRIP' },
  { src: 'https://unpkg.com/higlass@1.13.6/dist/hglib.js',
    integrity: 'sha384-XqitAjFMCN9u+d4QVwLhc27ZF99A1r3jJaKh6eGL6dq6vg7mlY0xLp5k3V+ylprs' },
];

let loading: Promise<void> | null = null;

function loadScript(src: string, integrity: string): Promise<void> {
  const existing = document.querySelector<HTMLScriptElement>(`script[src="${src}"]`);
  if (existing?.dataset['loaded'] === '1') return Promise.resolve();
  existing?.remove();                                      // a previous failed attempt
  return new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = src;
    s.integrity = integrity;
    s.crossOrigin = 'anonymous';
    s.async = false;
    s.onload = () => { s.dataset['loaded'] = '1'; resolve(); };
    s.onerror = () => reject(new Error(`Could not load ${src}`));
    document.head.appendChild(s);
  });
}

/** Resolves once `hglib` is available as a global. */
export function loadHiglass(): Promise<void> {
  if (typeof (window as any).hglib !== 'undefined') return Promise.resolve();
  if (!loading) {
    loading = HIGLASS_SCRIPTS.reduce<Promise<void>>(
      (chain, s) => chain.then(() => loadScript(s.src, s.integrity)), Promise.resolve())
      .catch(err => { loading = null; throw err; });
  }
  return loading;
}
