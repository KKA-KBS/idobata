export function participantId(req, supplied) {
  const header = req.headers?.["x-amzn-oidc-identity"];
  if (typeof header === "string" && header.trim()) return header.trim();
  return supplied;
}
