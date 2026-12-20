// Turns a failed wallet / contract call into a message the user can act on.
// Custom errors are decoded from the contract ABI, so the text comes from the chain, not from string matching.
export const MESSAGES = {
  PublisherNotRegistered: () => "Цей гаманець не зареєстрований як видавець. Спочатку зареєструйтеся на вкладці «Публікація».",
  PublisherAlreadyRegistered: () => "Цей гаманець уже зареєстрований як видавець.",
  ArticleAlreadyExists: () => "Стаття з таким самим змістом уже зареєстрована: хеш тексту має бути унікальним.",
  InvalidHash: () => "Хеш тексту порожній.",
  InvalidName: () => "Назва видавця порожня або задовга.",
  EmptyCID: () => "Не вказано CID файлу.",
  AccessControlUnauthorizedAccount: (a) => `Гаманець ${short(a?.[0])} не має потрібної ролі для цієї дії.`,
  EnforcedPause: () => "Контракт призупинено адміністратором.",
  ScoreAlreadySubmitted: (a) => `Для статті ${a?.[0]} оцінку вже записано.`,
  InactiveModelVersion: (a) => `Версія моделі ${a?.[0]} неактивна або не існує.`,
  InvalidModelHash: () => "Хеш моделі порожній.",
  ArticleNotFound: (a) => `Статтю ${a?.[0]} не знайдено.`,
  ScoreNotAvailable: () => "Оракул ще не оцінив цю статтю: раунд перевірки можна відкрити лише після оцінки моделі.",
  RoundAlreadyOpen: () => "Раунд перевірки цієї статті вже відкрито.",
  RoundNotOpen: () => "Для цієї статті немає відкритого раунду перевірки.",
  RoundNotFound: () => "Такого раунду не існує.",
  RoundNotFinalized: () => "Раунд ще не завершено: виплату можна забрати після завершення.",
  StakeTooSmall: (a) => `Стейк замалий: мінімум ${a?.[1] !== undefined ? Number(a[1]) / 1e18 : "?"} ETH.`,
  AlreadyStaked: () => "Цей гаманець уже зробив ставку в цьому раунді.",
  InvalidSide: () => "Оберіть варіант: справжня чи фейк.",
  VotingClosed: () => "Час голосування вийшов. Завершіть раунд.",
  VotingNotFinished: () => "Час голосування ще не вийшов: завершити раунд можна після дедлайну.",
  OppositeSideHasStakes: () => "Забрати ставку не можна: на протилежному боці вже є ставки.",
  NothingToClaim: () => "У цьому раунді в гаманця немає ставки.",
  AlreadyClaimed: () => "Виплату вже отримано.",
  TransferFailed: () => "Не вдалося переказати ETH.",
  InvalidTransition: () => "Цей перехід статусу статті заборонений автоматом станів.",
};

export const short = (a) => (a ? `${String(a).slice(0, 6)}…${String(a).slice(-4)}` : "");

export function decodeError(error, iface) {
  if (!error) return "Невідома помилка.";
  if (error.code === "ACTION_REJECTED" || error.code === 4001) return "Ви скасували дію у гаманці. Транзакцію не надіслано.";
  const data = error.data || error.info?.error?.data || error.error?.data;
  if (iface && typeof data === "string" && data.startsWith("0x") && data.length >= 10) {
    try {
      const parsed = iface.parseError(data);
      if (parsed) {
        const f = MESSAGES[parsed.name];
        return f ? f(Array.from(parsed.args)) : `Контракт відхилив дію: ${parsed.name}.`;
      }
    } catch { /* unknown selector: fall through */ }
  }
  if (error.code === "NETWORK_ERROR" || /failed to fetch|network/i.test(error.message || "")) return "Немає зв'язку з мережею або сервером. Перевірте, що вузол і API запущені.";
  if (error.code === "INSUFFICIENT_FUNDS") return "Недостатньо коштів на гаманці для оплати газу.";
  return error.shortMessage || error.message || String(error);
}
