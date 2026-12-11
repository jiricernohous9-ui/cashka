// Ostrá konfigurace (vzor). Hodnoty z registrace aplikace „Cashka“ v Entra (Přehled).
// Client ID a tenant ID nejsou hesla, jsou to veřejné identifikátory. Přístup k datům hlídají
// práva ke složce Payments: každý vidí jen to, k čemu má přístup svým školním účtem.
export default {
  rezim: "ostry",
  zaklad: "https://graph.microsoft.com/v1.0",
  clientId: "43da1fa1-c04d-4f3e-9b6e-ca48a5525ab6",
  tenantId: "aba3d70a-4ff1-466b-bb22-408b1c51ea1b",
  // Delegovaná práva (souhlas správce udělen 10. 12.). Maily přes Graph přibudou v kroku 9.
  scopes: ["User.Read", "Files.ReadWrite.All"],
  // Koncepty upomínek ve schránce jídelny (Mail.ReadWrite.Shared, souhlas správce 11. 12.). Nic se neodesílá.
  schranka: "stravovani@gmvv.cz",
  scopesPosta: ["Mail.ReadWrite.Shared"],
};
