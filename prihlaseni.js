// Přihlášení školním účtem (Microsoft Entra ID, MSAL, SPA s PKCE, bez hesla v kódu). Převzato z EVO.
// V režimu test se nepřihlašuje nic, token je null.
//
// Ostrý režim potřebuje knihovnu MSAL uloženou vedle stránky: vendor/msal-browser.min.js
// (balíček @azure/msal-browser z npm). Z CDN ji Microsoft načítat nedoporučuje.

let msal = null, ucet = null, scopes = [];

export async function prihlas(cfg) {
  if (cfg.rezim === "test") return { jmeno: "Testovací režim (vymyšlená data)", token: async () => null, odhlas: null };
  if (!window.msal) await nactiSkript("vendor/msal-browser.min.js");
  scopes = cfg.scopes;
  msal = new window.msal.PublicClientApplication({
    auth: { clientId: cfg.clientId, authority: `https://login.microsoftonline.com/${cfg.tenantId}`, redirectUri: location.origin + location.pathname },
    cache: { cacheLocation: "sessionStorage" },   // po zavření okna se přihlášení zapomene
  });
  await msal.initialize();
  const navrat = await msal.handleRedirectPromise();
  ucet = navrat?.account || msal.getAllAccounts()[0] || null;
  if (!ucet) { await msal.loginRedirect({ scopes }); return new Promise(() => {}); }  // stránka odejde na přihlášení
  msal.setActiveAccount(ucet);
  return { jmeno: ucet.name || ucet.username, token, odhlas: () => msal.logoutRedirect({ account: ucet }) };
}

async function token() {
  try {
    return (await msal.acquireTokenSilent({ scopes, account: ucet })).accessToken;
  } catch (e) {
    if (e instanceof window.msal.InteractionRequiredAuthError) { await msal.acquireTokenRedirect({ scopes, account: ucet }); }
    throw e;
  }
}

function nactiSkript(src) {
  return new Promise((ok, chyba) => {
    const s = document.createElement("script"); s.src = src;
    s.onload = ok; s.onerror = () => chyba(new Error("Chybí knihovna přihlášení (" + src + ")."));
    document.head.appendChild(s);
  });
}
