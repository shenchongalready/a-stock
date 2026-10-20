import { z } from "zod";

/**
 * 鉴权(FE-HANDOFF-029 校准):**登录态用 GET /auth/me**(200=用户 / 401=guest),
 * 非 /auth/status(那是系统鉴权配置)。login body=`{username_or_email,password}`,返 `{user,session}`。
 * /auth/me shape:`{id, username, display_name, email, role, status}`。
 */
export const authUserSchema = z
  .object({
    id: z.number(),
    username: z.string(),
    display_name: z.string().nullish(),
    email: z.string().nullish(),
    role: z.string().default("user"),
    status: z.string().nullish(),
  })
  .passthrough();
export type AuthUser = z.infer<typeof authUserSchema>;

/** POST /auth/login → {user, session};session 容许存在(strip 不报错)。 */
export const loginResultSchema = z.object({ user: authUserSchema });
