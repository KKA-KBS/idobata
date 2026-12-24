// 管理者の操作の入口（/admin/api/*）を、市民向けの入口（/api/*）と分ける。
// ALB は /admin/* に必ず Cognito の認証をかけ、x-amzn-oidc-* ヘッダーを自分で付け直す。
// /api/* は市民に開くとき認証を外すので、そこに付いてきたヘッダーは誰でも書ける値として扱い、
// 管理者の判定には使わない（authMiddleware.js の isAdminRequest）。
// ルートの定義はフォーク元のまま 1 つで済むよう、ここで /api/* に読み替える。
const ADMIN_ENTRY = "/admin";

export function adminEntry(req, _res, next) {
  req.adminEntry = req.url.startsWith(`${ADMIN_ENTRY}/api/`);
  if (req.adminEntry) req.url = req.url.slice(ADMIN_ENTRY.length);
  next();
}
