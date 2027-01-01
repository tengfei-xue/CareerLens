"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle, AlertTriangle, ArrowLeft, Check, CheckCircle2, Circle, Copy,
  Download, Eye, EyeOff, Loader2, RefreshCw, ShieldCheck, X,
} from "lucide-react";
import {
  fetchAuthCaptcha, isAuthApiError, isValidUsername, loginAccount,
  passwordProblem, recoverPassword, registerAccount,
} from "../../lib/local-auth-api";
import { resetWorkspaceAccess } from "../../lib/workspace-access";

type View = "login" | "register" | "recovery-saved" | "recover" | "reset-done";
type Captcha = { captchaId: string; image: string };
type FieldError = { text: string; field: string };

const USERNAME_HINT = "3–32 位，英文字母开头，可含数字或 . _ -";

function evalPwd(pwd: string) {
  const checks = [
    { label: "至少 8 位", ok: Array.from(pwd).length >= 8 },
    { label: "含大小写字母", ok: /[a-z]/.test(pwd) && /[A-Z]/.test(pwd) },
    { label: "含数字", ok: /\d/.test(pwd) },
    { label: "含符号", ok: /[^a-zA-Z0-9]/.test(pwd) },
  ];
  const score = checks.filter((c) => c.ok).length;
  const meta = score <= 1 ? { text: "弱", bar: "bg-rose-500", tc: "text-rose-600" }
    : score === 2 ? { text: "一般", bar: "bg-amber-500", tc: "text-amber-600" }
    : score === 3 ? { text: "良好", bar: "bg-[#0066ff]", tc: "text-[#0066ff]" }
    : { text: "强", bar: "bg-emerald-500", tc: "text-emerald-600" };
  return { checks, score, ...meta };
}

function fieldForCode(code: string): string {
  if (code.startsWith("CAPTCHA")) return "captcha";
  if (code.startsWith("USERNAME")) return "username";
  if (code === "PASSWORD_TOO_WEAK" || code === "PASSWORD_TOO_LONG") return "password";
  if (code === "INVALID_CREDENTIALS") return "password";
  if (code.startsWith("RECOVERY")) return "code";
  return "";
}

const DOC_TERMS = [
  "CareerLens 为个人求职研究与面试准备工具。使用本服务时，请妥善保管你的登录密码、恢复码及自定义模型 API 密钥。",
  "本系统采用用户名与密码认证，不依赖邮箱或手机号；请务必妥善保存注册或重置密码后生成的一次性恢复码。",
];
const DOC_PRIVACY = [
  "你的个人背景、目标岗位、收藏资料及准备报告均隔离在你的独立工作区中。",
  "自定义模型 API 密钥在服务端加密存储，不会明文回传或写入报告快照。",
];

export default function AuthPage() {
  const [view, setView] = useState<View>("login");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<FieldError | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [docKind, setDocKind] = useState<"terms" | "privacy" | null>(null);

  const [loginUser, setLoginUser] = useState("");
  const [loginPwd, setLoginPwd] = useState("");
  const [rememberMe, setRememberMe] = useState(true);
  const [showLoginCaptcha, setShowLoginCaptcha] = useState(false);

  const [regUser, setRegUser] = useState("");
  const [regPwd, setRegPwd] = useState("");
  const [regConfirm, setRegConfirm] = useState("");
  const [agreed, setAgreed] = useState(false);
  const [termsShake, setTermsShake] = useState(false);

  const [recUser, setRecUser] = useState("");
  const [recCode, setRecCode] = useState("");
  const [recPwd, setRecPwd] = useState("");
  const [recConfirm, setRecConfirm] = useState("");

  const [savedCode, setSavedCode] = useState("");
  const [savedUser, setSavedUser] = useState("");
  const [savedAck, setSavedAck] = useState(false);
  const [sessionCreated, setSessionCreated] = useState(false);

  const [captchaMap, setCaptchaMap] = useState<Partial<Record<"login" | "register" | "recover", Captcha>>>({});
  const captchaRequest = useRef(0);
  const [captchaInput, setCaptchaInput] = useState("");
  const [capsOn, setCapsOn] = useState(false);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const shakeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const showToast = useCallback((message: string) => {
    setToast(message);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 2500);
  }, []);

  const refreshCaptcha = useCallback(async (target: "login" | "register" | "recover") => {
    const request = ++captchaRequest.current;
    setCaptchaInput("");
    setCaptchaMap((prev) => ({ ...prev, [target]: undefined }));
    try {
      const challenge = await fetchAuthCaptcha();
      if (captchaRequest.current !== request) return;
      setCaptchaMap((prev) => ({ ...prev, [target]: { captchaId: challenge.captcha_id, image: challenge.image } }));
    } catch (failure) {
      if (captchaRequest.current !== request) return;
      setError({ text: isAuthApiError(failure) ? failure.message : "验证码加载失败，请刷新", field: "captcha" });
    }
  }, []);

  const switchView = useCallback((next: View) => {
    captchaRequest.current += 1;
    setView(next);
    setError(null);
    setCaptchaInput("");
    setCapsOn(false);
    setLoading(false);
    setShowLoginCaptcha(false);
    if (next === "register") void refreshCaptcha("register");
    if (next === "recover") void refreshCaptcha("recover");
  }, [refreshCaptcha]);

  const failAndFocus = useCallback((text: string, field: string) => {
    setError({ text, field });
    requestAnimationFrame(() => {
      document.getElementById(`auth-${field}`)?.focus();
    });
  }, []);

  const trackCaps = useCallback((event: React.KeyboardEvent<HTMLInputElement>) => {
    setCapsOn(event.getModifierState?.("CapsLock") ?? false);
  }, []);

  const enterWorkspace = useCallback(() => {
    resetWorkspaceAccess();
    window.location.replace("/");
  }, []);

  const submitLogin = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    if (!isValidUsername(loginUser)) return failAndFocus("请输入有效的用户名", "username");
    // Existing passwords set in account settings can exceed 256 UTF-8 bytes.
    if (Array.from(loginPwd).length < 8) return failAndFocus("密码长度至少为 8 位", "password");
    const challenge = showLoginCaptcha ? captchaMap.login : undefined;
    if (showLoginCaptcha && (!challenge || !captchaInput.trim())) {
      return failAndFocus("请先完成图形验证码校验", "captcha");
    }
    setLoading(true);
    try {
      await loginAccount({
        username: loginUser.trim(),
        password: loginPwd,
        remember_me: rememberMe,
        ...(challenge ? { captcha_id: challenge.captchaId, captcha_code: captchaInput.trim().toUpperCase() } : {}),
      });
      showToast(rememberMe ? "登录成功，30 天内将自动登录" : "登录成功，正在进入工作台");
      enterWorkspace();
    } catch (failure) {
      setLoading(false);
      if (!isAuthApiError(failure)) return failAndFocus("网络连接失败，请稍后重试", "");
      setError({ text: failure.message, field: fieldForCode(failure.code) });
      if (failure.captchaRequired) {
        setShowLoginCaptcha(true);
        void refreshCaptcha("login");
      } else if (failure.code.startsWith("CAPTCHA")) {
        void refreshCaptcha("login");
      }
    }
  };

  const submitRegister = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    if (!isValidUsername(regUser)) return failAndFocus(USERNAME_HINT, "username");
    const problem = passwordProblem(regPwd);
    if (problem) return failAndFocus(problem, "password");
    if (regPwd !== regConfirm) return failAndFocus("两次输入的密码不一致", "confirm");
    const challenge = captchaMap.register;
    if (!challenge || !captchaInput.trim()) return failAndFocus("请先完成图形验证码校验", "captcha");
    if (!agreed) {
      setTermsShake(true);
      if (shakeTimer.current) clearTimeout(shakeTimer.current);
      shakeTimer.current = setTimeout(() => setTermsShake(false), 400);
      return failAndFocus("请先阅读并同意服务条款与隐私政策", "");
    }
    setLoading(true);
    try {
      const result = await registerAccount({
        username: regUser.trim(),
        password: regPwd,
        captcha_id: challenge.captchaId,
        captcha_code: captchaInput.trim().toUpperCase(),
      });
      setSavedUser(result.username || regUser.trim());
      setSessionCreated(result.session_created !== false);
      setSavedCode(result.recovery_code);
      setSavedAck(false);
      setCaptchaMap((prev) => ({ ...prev, register: undefined }));
      setRegPwd("");
      setRegConfirm("");
      switchView("recovery-saved");
    } catch (failure) {
      setLoading(false);
      if (!isAuthApiError(failure)) return failAndFocus("网络连接失败，请稍后重试", "");
      setError({ text: failure.message, field: fieldForCode(failure.code) });
      void refreshCaptcha("register");
    }
  };

  const submitRecover = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    if (!isValidUsername(recUser)) return failAndFocus("请输入有效的用户名", "username");
    if (!recCode.trim()) return failAndFocus("请输入有效的账户恢复码", "code");
    const problem = passwordProblem(recPwd);
    if (problem) return failAndFocus(problem, "password");
    if (recPwd !== recConfirm) return failAndFocus("两次输入的新密码不一致", "confirm");
    const challenge = captchaMap.recover;
    if (!challenge || !captchaInput.trim()) return failAndFocus("请先完成图形验证码校验", "captcha");
    setLoading(true);
    try {
      const result = await recoverPassword({
        username: recUser.trim(),
        recovery_code: recCode.trim(),
        new_password: recPwd,
        captcha_id: challenge.captchaId,
        captcha_code: captchaInput.trim().toUpperCase(),
      });
      setSavedUser(result.username || recUser.trim());
      setSavedCode(result.recovery_code);
      setSavedAck(false);
      setCaptchaMap((prev) => ({ ...prev, recover: undefined }));
      setRecCode("");
      setRecPwd("");
      setRecConfirm("");
      switchView("reset-done");
    } catch (failure) {
      setLoading(false);
      if (!isAuthApiError(failure)) return failAndFocus("网络连接失败，请稍后重试", "");
      setError({ text: failure.message, field: fieldForCode(failure.code) });
      void refreshCaptcha("recover");
    }
  };

  const returnToLogin = () => {
    setLoginUser(savedUser);
    setLoginPwd("");
    setSavedCode("");
    switchView("login");
  };

  const copySavedCode = async () => {
    try {
      await navigator.clipboard.writeText(savedCode);
      showToast("恢复码已复制到剪贴板");
    } catch {
      showToast("复制失败，请手动复制或下载恢复码");
    }
  };
  const downloadSavedCode = () => {
    const content = `CareerLens 账户恢复码\n\n用户名：${savedUser || "(未填写)"}\n恢复码：${savedCode}\n\n请妥善保存。此恢复码仅可使用一次，重置密码后会生成新的恢复码。`;
    const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `careerlens-recovery-${(savedUser || "account").replace(/[^a-zA-Z0-9._-]/g, "_")}.txt`;
    anchor.click();
    URL.revokeObjectURL(url);
    showToast("已下载恢复码备份文件");
  };

  useEffect(() => () => {
    if (toastTimer.current) clearTimeout(toastTimer.current);
    if (shakeTimer.current) clearTimeout(shakeTimer.current);
  }, []);

  const inputClass = (field: string) => `cl-input ${error?.field === field ? "has-error" : ""}`;
  const activeCaptcha = view === "login" ? (showLoginCaptcha ? captchaMap.login : undefined) : captchaMap[view === "recover" ? "recover" : "register"];

  const captchaField = (target: "login" | "register" | "recover") => (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <label htmlFor="auth-captcha" className="text-[12.5px] font-medium text-slate-700">图形验证码</label>
        <button type="button" onClick={() => void refreshCaptcha(target)}
          className="text-[11px] text-slate-400 hover:text-[#0066ff] inline-flex items-center gap-1 transition-colors">
          <RefreshCw className="h-3 w-3" /><span>换一张</span>
        </button>
      </div>
      <div className="flex items-center gap-2.5">
        <input id="auth-captcha" type="text" maxLength={4} value={captchaInput}
          onChange={(event) => { setCaptchaInput(event.target.value.toUpperCase()); setError(null); }}
          placeholder="输入 4 位字符" autoComplete="off"
          className={`${inputClass("captcha")} flex-1 font-mono tracking-[0.12em] uppercase`} />
        <button type="button" onClick={() => void refreshCaptcha(target)} title="点击刷新验证码" aria-label="刷新图形验证码"
          className="captcha-box">
          {activeCaptcha ? <img src={activeCaptcha.image} alt="图形验证码" className="h-full w-full object-cover" /> : null}
        </button>
      </div>
    </div>
  );

  const usernameHint = (value: string) => {
    if (!value.trim()) return <span className="text-[11px] text-slate-400">{USERNAME_HINT}</span>;
    return isValidUsername(value)
      ? <span className="text-[11px] text-emerald-600">格式可用</span>
      : <span className="text-[11px] text-rose-600">{USERNAME_HINT}</span>;
  };

  const segWrap = (active: "login" | "register") => (
    <div className="seg-wrap" role="tablist">
      <button type="button" className={`seg-btn ${active === "login" ? "active" : ""}`} disabled={loading} onClick={() => switchView("login")}>登录</button>
      <button type="button" className={`seg-btn ${active === "register" ? "active" : ""}`} disabled={loading} onClick={() => switchView("register")}>创建账户</button>
    </div>
  );

  const errorBanner = error ? (
    <div className="flex items-center gap-2 rounded-[10px] border border-rose-200/80 bg-rose-50 px-3 py-2 text-[12.5px] text-rose-700">
      <AlertCircle className="h-3.5 w-3.5 shrink-0" /><span>{error.text}</span>
    </div>
  ) : null;

  const recoveryCard = (props: { title: string; subtitle: string; cta: string; onCta: () => void }) => (
    <div className="view-enter space-y-5">
      <div className="flex flex-col items-center space-y-2 text-center">
        <div className="flex h-11 w-11 items-center justify-center rounded-full border border-emerald-200/70 bg-emerald-50 text-emerald-600">
          <ShieldCheck className="h-5 w-5" />
        </div>
        <h1 className="text-[19px] font-semibold tracking-[-0.02em] text-slate-900">{props.title}</h1>
        <p className="text-[12.5px] leading-relaxed text-slate-500">{props.subtitle}</p>
      </div>
      <div className="space-y-3 rounded-xl border border-slate-900/[0.08] bg-[#f8fafc] p-4">
        <code className="block select-all text-center font-mono text-[15.5px] font-semibold tracking-[0.06em] text-slate-900">{savedCode}</code>
        <div className="grid grid-cols-2 gap-2">
          <button type="button" onClick={copySavedCode} className="btn-secondary"><Copy className="h-3.5 w-3.5" /><span>复制恢复码</span></button>
          <button type="button" onClick={downloadSavedCode} className="btn-secondary"><Download className="h-3.5 w-3.5" /><span>下载 .txt 备份</span></button>
        </div>
      </div>
      <label className="flex cursor-pointer select-none items-center gap-2 text-[12.5px] text-slate-600">
        <input type="checkbox" checked={savedAck} onChange={(event) => { setSavedAck(event.target.checked); }} className="cl-check" />
        <span>我已将恢复码妥善保存</span>
      </label>
      <button type="button" disabled={!savedAck} onClick={props.onCta} className="btn-primary">{props.cta}</button>
    </div>
  );

  return (
    <div className="bg-atmosphere relative flex min-h-screen flex-col items-center justify-center px-4 py-8 sm:px-6">
      <style dangerouslySetInnerHTML={{ __html: AUTH_PAGE_CSS }} />
      <div className="bg-grid" />
      <div className="relative z-10 w-full max-w-[424px]">
        <div className="mb-5 flex items-center justify-center gap-2.5">
          <div className="brand-mark flex h-8 w-8 items-center justify-center rounded-[9px] text-[12px] font-bold text-white">CL</div>
          <span className="text-[16px] font-semibold tracking-[-0.025em] text-slate-900">CareerLens</span>
        </div>
        <div className="auth-card p-6 sm:p-7">
          {view === "login" ? (
            <div className="view-enter space-y-4">
              <div className="space-y-1 text-center">
                <h1 className="text-[20px] font-semibold tracking-[-0.025em] text-slate-900">欢迎回来</h1>
                <p className="text-[13px] text-slate-500">使用用户名与密码登录你的工作台</p>
              </div>
              {segWrap("login")}
              <form className="space-y-3.5" onSubmit={submitLogin}>
                <div className="space-y-1.5">
                  <label htmlFor="auth-username" className="block text-[12.5px] font-medium text-slate-700">用户名</label>
                  <input id="auth-username" type="text" value={loginUser} autoComplete="username" placeholder="输入用户名"
                    onChange={(event) => { setLoginUser(event.target.value); setError(null); }}
                    className={inputClass("username")} />
                </div>
                <PwdField id="password" label="密码" value={loginPwd} onChange={(value) => { setLoginPwd(value); setError(null); }}
                  placeholder="输入登录密码" autoComplete="current-password" capsOn={capsOn} trackCaps={trackCaps}
                  inputClass={inputClass}
                  labelRight={
                    <button type="button" disabled={loading} onClick={() => { setRecUser(loginUser); switchView("recover"); }}
                      className="text-[12px] text-[#0066ff] hover:underline">忘记密码？</button>
                  } />
                {showLoginCaptcha ? captchaField("login") : null}
                <label className="flex cursor-pointer select-none items-center gap-2 pt-0.5 text-[12px] text-slate-600">
                  <input type="checkbox" checked={rememberMe} onChange={(event) => setRememberMe(event.target.checked)} className="cl-check" />
                  <span>30 天内自动登录</span>
                </label>
                {errorBanner}
                <button type="submit" disabled={loading} className="btn-primary">
                  {loading ? (<><Loader2 className="h-4 w-4 animate-spin" /><span>正在登录…</span></>) : <span>登录</span>}
                </button>
              </form>
            </div>
          ) : null}
          {view === "register" ? (
            <div className="view-enter space-y-4">
              <div className="space-y-1 text-center">
                <h1 className="text-[20px] font-semibold tracking-[-0.025em] text-slate-900">创建账户</h1>
                <p className="text-[13px] text-slate-500">昵称可在进入工作台后随时设置</p>
              </div>
              {segWrap("register")}
              <form className="space-y-3" onSubmit={submitRegister}>
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <label htmlFor="auth-username" className="text-[12.5px] font-medium text-slate-700">用户名</label>
                    {usernameHint(regUser)}
                  </div>
                  <input id="auth-username" type="text" value={regUser} autoComplete="username" placeholder="例如：lin_dev"
                    onChange={(event) => { setRegUser(event.target.value); setError(null); }}
                    className={inputClass("username")} />
                </div>
                <PwdField id="password" label="设置密码" value={regPwd} onChange={(value) => { setRegPwd(value); setError(null); }}
                  placeholder="设置登录密码" autoComplete="new-password" showStrength capsOn={capsOn} trackCaps={trackCaps}
                  inputClass={inputClass} />
                <PwdField id="confirm" label="确认密码" value={regConfirm} onChange={(value) => { setRegConfirm(value); setError(null); }}
                  placeholder="再次输入密码" autoComplete="new-password" matchValue={regPwd}
                  capsOn={capsOn} trackCaps={trackCaps} inputClass={inputClass} />
                {captchaField("register")}
                <label className={`-mx-2 flex cursor-pointer select-none items-start gap-2 rounded-lg px-2 py-1.5 text-[12px] leading-relaxed text-slate-500 transition-colors ${termsShake ? "shake bg-rose-50 ring-1 ring-rose-200" : ""}`}>
                  <input type="checkbox" checked={agreed} onChange={(event) => { setAgreed(event.target.checked); setError(null); }} className="cl-check mt-0.5" />
                  <span>我已阅读并同意 <button type="button" onClick={(event) => { event.preventDefault(); setDocKind("terms"); }} className="text-[#0066ff] hover:underline">服务条款</button> 和 <button type="button" onClick={(event) => { event.preventDefault(); setDocKind("privacy"); }} className="text-[#0066ff] hover:underline">隐私政策</button></span>
                </label>
                {errorBanner}
                <button type="submit" disabled={loading} className="btn-primary">
                  {loading ? (<><Loader2 className="h-4 w-4 animate-spin" /><span>正在创建…</span></>) : <span>创建账户并自动登录</span>}
                </button>
              </form>
            </div>
          ) : null}
          {view === "recovery-saved" ? recoveryCard({
            title: "保存你的账户恢复码",
            subtitle: sessionCreated ? "忘记密码时可用此恢复码重置。恢复码仅显示一次。" : "账户已创建。请保存一次性恢复码后登录。",
            cta: sessionCreated ? "进入工作台" : "返回登录",
            onCta: sessionCreated ? enterWorkspace : returnToLogin,
          }) : null}
          {view === "recover" ? (
            <div className="view-enter space-y-4">
              <button type="button" disabled={loading} onClick={() => switchView("login")}
                className="inline-flex items-center gap-1 text-[12.5px] text-slate-500 hover:text-slate-800">
                <ArrowLeft className="h-3.5 w-3.5" /><span>返回登录</span>
              </button>
              <div className="space-y-1">
                <h1 className="text-[20px] font-semibold tracking-[-0.025em] text-slate-900">用恢复码重置密码</h1>
                <p className="text-[12.5px] text-slate-500">输入注册时保存的一次性恢复码以设置新密码。</p>
              </div>
              <form className="space-y-3" onSubmit={submitRecover}>
                <div className="space-y-1.5">
                  <label htmlFor="auth-username" className="block text-[12.5px] font-medium text-slate-700">用户名</label>
                  <input id="auth-username" type="text" value={recUser} autoComplete="username" placeholder="输入你的用户名"
                    onChange={(event) => { setRecUser(event.target.value); setError(null); }}
                    className={inputClass("username")} />
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="auth-code" className="block text-[12.5px] font-medium text-slate-700">账户恢复码</label>
                  <input id="auth-code" type="text" value={recCode} placeholder="例如：CLRS-XXXX-XXXX-XXXX"
                    onChange={(event) => { setRecCode(event.target.value); setError(null); }}
                    className={`${inputClass("code")} font-mono text-[13px] tracking-[0.04em]`} />
                </div>
                <PwdField id="password" label="新密码" value={recPwd} onChange={(value) => { setRecPwd(value); setError(null); }}
                  placeholder="设置新密码" autoComplete="new-password" showStrength capsOn={capsOn} trackCaps={trackCaps}
                  inputClass={inputClass} />
                <PwdField id="confirm" label="确认新密码" value={recConfirm} onChange={(value) => { setRecConfirm(value); setError(null); }}
                  placeholder="再次输入新密码" autoComplete="new-password" matchValue={recPwd}
                  capsOn={capsOn} trackCaps={trackCaps} inputClass={inputClass} />
                {captchaField("recover")}
                {errorBanner}
                <button type="submit" disabled={loading} className="btn-primary">
                  {loading ? (<><Loader2 className="h-4 w-4 animate-spin" /><span>正在重置…</span></>) : <span>重置密码</span>}
                </button>
              </form>
            </div>
          ) : null}
          {view === "reset-done" ? recoveryCard({
            title: "密码已重置，请保存新恢复码",
            subtitle: "旧恢复码已失效。请妥善保存下方新生成的恢复码，再使用新密码登录。",
            cta: "返回登录",
            onCta: returnToLogin,
          }) : null}
        </div>
        <div className="mt-5 flex items-center justify-center gap-3 text-[12px] text-slate-400">
          <button type="button" onClick={() => setDocKind("terms")} className="transition-colors hover:text-slate-600">服务条款</button>
          <span>·</span>
          <button type="button" onClick={() => setDocKind("privacy")} className="transition-colors hover:text-slate-600">隐私政策</button>
        </div>
      </div>
      {docKind ? (
        <div className="modal-backdrop" role="presentation" onClick={(event) => { if (event.target === event.currentTarget) setDocKind(null); }}>
          <div className="w-full max-w-[460px] space-y-4 rounded-2xl border border-slate-900/[0.08] bg-white p-6 shadow-2xl">
            <div className="flex items-center justify-between gap-3">
              <h3 className="text-[16px] font-semibold text-slate-900">{docKind === "terms" ? "服务条款" : "隐私政策"}</h3>
              <button type="button" onClick={() => setDocKind(null)} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700" aria-label="关闭">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="max-h-[280px] space-y-2.5 overflow-y-auto pr-1 text-[13px] leading-relaxed text-slate-600">
              {(docKind === "terms" ? DOC_TERMS : DOC_PRIVACY).map((line) => <p key={line}>{line}</p>)}
            </div>
            <div className="flex justify-end pt-1">
              <button type="button" onClick={() => setDocKind(null)} className="h-9 rounded-lg bg-slate-900 px-4 text-[13px] font-medium text-white hover:bg-slate-800">我知道了</button>
            </div>
          </div>
        </div>
      ) : null}
      <div className={`toast ${toast ? "show" : ""}`} role="status">
        <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" /><span>{toast}</span>
      </div>
    </div>
  );
}

function PwdField(props: {
  id: string; label: string; value: string; onChange: (value: string) => void;
  placeholder: string; autoComplete: string; showStrength?: boolean; matchValue?: string;
  capsOn: boolean; trackCaps: (event: React.KeyboardEvent<HTMLInputElement>) => void;
  inputClass: (field: string) => string;
  labelRight?: React.ReactNode;
}) {
  const [visible, setVisible] = useState(false);
  const strength = props.showStrength && props.value ? evalPwd(props.value) : null;
  const matchHint = props.matchValue !== undefined && props.value
    ? props.matchValue === props.value
      ? <div className="flex items-center gap-1 text-[11px] text-emerald-700"><Check className="h-3 w-3" /><span>两次输入一致</span></div>
      : <div className="flex items-center gap-1 text-[11px] text-rose-600"><X className="h-3 w-3" /><span>两次输入不一致</span></div>
    : null;
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <label htmlFor={`auth-${props.id}`} className="text-[12.5px] font-medium text-slate-700">{props.label}</label>
        {props.labelRight ?? null}
      </div>
      <div className="relative">
        <input id={`auth-${props.id}`} type={visible ? "text" : "password"} value={props.value}
          autoComplete={props.autoComplete} placeholder={props.placeholder}
          onKeyDown={props.trackCaps} onKeyUp={props.trackCaps}
          onChange={(event) => props.onChange(event.target.value)}
          className={`${props.inputClass(props.id)} pr-10`} />
        <button type="button" onClick={() => setVisible((prev) => !prev)}
          className="absolute right-2.5 top-1/2 -translate-y-1/2 p-1 text-slate-400 hover:text-slate-700" aria-label="切换密码显示">
          {visible ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
        </button>
      </div>
      {props.capsOn ? (
        <div className="flex items-center gap-1 text-[11px] text-amber-600">
          <AlertTriangle className="h-3 w-3" /><span>当前已开启大写锁定（Caps Lock）</span>
        </div>
      ) : null}
      {strength ? (
        <div className="space-y-1.5 pt-1.5">
          <div className="flex items-center gap-2">
            <div className="grid flex-1 grid-cols-4 gap-1">
              {[1, 2, 3, 4].map((step) => (
                <span key={step} className={`h-1 rounded-full transition-colors ${step <= strength.score ? strength.bar : "bg-slate-200"}`} />
              ))}
            </div>
            <span className={`w-7 text-right text-[11px] font-medium ${strength.tc}`}>{strength.text}</span>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {strength.checks.map((check) => (
              <span key={check.label} className={`inline-flex items-center gap-1 text-[11px] ${check.ok ? "text-emerald-700" : "text-slate-400"}`}>
                {check.ok ? <Check className="h-3 w-3 shrink-0" /> : <Circle className="h-3 w-3 shrink-0" />}{check.label}
              </span>
            ))}
          </div>
        </div>
      ) : null}
      {matchHint}
    </div>
  );
}

const AUTH_PAGE_CSS = `
.bg-atmosphere {
  background:
    radial-gradient(760px 400px at 50% 0%, rgba(0, 102, 255, 0.08), transparent 68%),
    radial-gradient(500px 300px at 85% 95%, rgba(56, 189, 248, 0.055), transparent 65%),
    #f5f6f8;
}
.bg-grid {
  position: fixed; inset: 0; pointer-events: none;
  background-image:
    linear-gradient(to right, rgba(15, 23, 42, 0.032) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(15, 23, 42, 0.032) 1px, transparent 1px);
  background-size: 44px 44px;
  mask-image: radial-gradient(ellipse 68% 60% at 50% 34%, #000 18%, transparent 78%);
  -webkit-mask-image: radial-gradient(ellipse 68% 60% at 50% 34%, #000 18%, transparent 78%);
}
.auth-card {
  background: #ffffff;
  border-radius: 18px;
  box-shadow:
    0 0 0 1px rgba(15, 23, 42, 0.065),
    0 2px 4px rgba(15, 23, 42, 0.03),
    0 16px 40px -12px rgba(15, 23, 42, 0.09);
}
.brand-mark {
  background: linear-gradient(180deg, #1a7aff 0%, #005ce6 100%);
  box-shadow:
    0 0 0 1px rgba(0, 82, 204, 0.35),
    0 4px 12px -2px rgba(0, 102, 255, 0.36),
    inset 0 1px 0 rgba(255, 255, 255, 0.28);
}
.cl-input {
  height: 40px; width: 100%;
  border-radius: 10px;
  border: 1px solid rgba(15, 23, 42, 0.12);
  background: #ffffff;
  padding: 0 12px;
  font-size: 13.5px; color: #0f172a;
  transition: border-color 140ms ease, box-shadow 140ms ease;
}
.cl-input::placeholder { color: #94a3b8; }
.cl-input:hover { border-color: rgba(15, 23, 42, 0.22); }
.cl-input:focus {
  outline: none; border-color: #0066ff;
  box-shadow: 0 0 0 3px rgba(0, 102, 255, 0.14);
}
.cl-input.has-error { border-color: rgba(239, 68, 68, 0.65); }
.cl-input:-webkit-autofill,
.cl-input:-webkit-autofill:hover,
.cl-input:-webkit-autofill:focus {
  -webkit-box-shadow: 0 0 0 40px #ffffff inset;
  -webkit-text-fill-color: #0f172a;
  caret-color: #0f172a;
}
.captcha-box {
  height: 40px; width: 112px; flex-shrink: 0;
  border-radius: 10px; border: 1px solid rgba(15, 23, 42, 0.12);
  overflow: hidden; cursor: pointer; background: #f8fafc;
  transition: border-color 140ms ease;
}
.captcha-box:hover { border-color: rgba(0, 102, 255, 0.45); }
.btn-primary {
  height: 41px; width: 100%;
  border: none; border-radius: 10px;
  background: linear-gradient(180deg, #1474ff 0%, #0060ee 100%);
  color: #ffffff; font-size: 13.5px; font-weight: 600;
  cursor: pointer; display: inline-flex; align-items: center; justify-content: center; gap: 8px;
  box-shadow:
    0 0 0 1px rgba(0, 82, 204, 0.32),
    0 2px 6px rgba(0, 102, 255, 0.22),
    inset 0 1px 0 rgba(255, 255, 255, 0.22);
  transition: all 140ms ease;
}
.btn-primary:hover { filter: brightness(0.97); transform: translateY(-0.5px); }
.btn-primary:active { transform: translateY(0); }
.btn-primary:disabled { opacity: 0.52; cursor: not-allowed; transform: none; }
.btn-secondary {
  height: 36px; border-radius: 9px;
  border: 1px solid rgba(15, 23, 42, 0.12);
  background: #ffffff; color: #0f172a;
  font-size: 12.5px; font-weight: 500;
  cursor: pointer; display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  transition: background 140ms ease, border-color 140ms ease;
}
.btn-secondary:hover { background: #f8fafc; border-color: rgba(15, 23, 42, 0.22); }
.seg-wrap {
  display: grid; grid-template-columns: 1fr 1fr;
  padding: 3px; border-radius: 10px; background: #eef1f5; gap: 2px;
}
.seg-btn {
  height: 32px; border: none; border-radius: 7.5px;
  background: transparent; font-size: 13px; font-weight: 500; color: #64748b;
  cursor: pointer; transition: all 140ms ease;
}
.seg-btn:hover { color: #0f172a; }
.seg-btn.active {
  background: #ffffff; color: #0f172a; font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}
.cl-check {
  appearance: none; width: 16px; height: 16px;
  border-radius: 5px; border: 1.5px solid rgba(15, 23, 42, 0.22);
  background: #fff; cursor: pointer; display: inline-grid; place-content: center; flex-shrink: 0;
  transition: all 130ms ease;
}
.cl-check:checked { border-color: #0066ff; background: #0066ff; }
.cl-check:checked::after {
  content: ""; width: 8px; height: 5px;
  border-left: 2px solid #fff; border-bottom: 2px solid #fff;
  transform: rotate(-45deg) translate(0.5px, -0.5px);
}
.modal-backdrop {
  position: fixed; inset: 0; z-index: 60;
  background: rgba(15, 23, 42, 0.34); backdrop-filter: blur(3px);
  display: flex; align-items: center; justify-content: center; padding: 20px;
}
.toast {
  position: fixed; top: 24px; left: 50%; transform: translateX(-50%) translateY(-10px);
  z-index: 80; background: #0f172a; color: #fff;
  padding: 9px 16px; border-radius: 10px;
  font-size: 12.5px; font-weight: 500;
  display: inline-flex; align-items: center; gap: 7px;
  box-shadow: 0 12px 30px rgba(15, 23, 42, 0.22);
  opacity: 0; pointer-events: none; transition: all 180ms ease; white-space: nowrap;
}
.toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }
@keyframes cl-shake {
  0%, 100% { transform: translateX(0); }
  20%, 60% { transform: translateX(-4px); }
  40%, 80% { transform: translateX(4px); }
}
.shake { animation: cl-shake 260ms ease; }
@keyframes cl-fade-up {
  from { opacity: 0; transform: translateY(6px); }
  to { opacity: 1; transform: translateY(0); }
}
.view-enter { animation: cl-fade-up 210ms cubic-bezier(0.22, 1, 0.36, 1) both; }
`;
