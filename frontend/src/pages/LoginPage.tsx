import { useRef } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { useNavigate, useLocation } from "react-router-dom";
import { useLogin } from "@/api/hooks/auth";
import { createLoginSubmission, isLatestAuthIntent } from "@/api/authCoordinator";
import { LoginBrandPanel, LoginFormPanel, loginSchema, type LoginFormValues } from "./LoginPageSections";


/** 登录页(PAGESPEC Login `.dc 2559`)。左深色品牌栏(去设计稿 glow 渐变,守铁律)+ 右 Apple 表单。 */
export default function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const login = useLogin();
  const {
    register,
    handleSubmit,
    setValue,
    formState: { errors },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { username: "", password: "", remember: true },
  });
  const submittingRef = useRef(false);

  const from = (location.state as { from?: string } | null)?.from;
  const onSubmit = (v: LoginFormValues) => {
    if (submittingRef.current) return;
    submittingRef.current = true;
    const submission = createLoginSubmission(v.username, v.password);
    setValue("password", "", { shouldDirty: false, shouldValidate: false });
    login.mutate(submission, {
      onSuccess: (result) => {
        if (isLatestAuthIntent(result.intentId)) {
          navigate(from && from !== "/login" ? from : "/", { replace: true });
        }
      },
      onSettled: () => {
        submittingRef.current = false;
        queueMicrotask(() => login.reset());
      },
    });
  };

  return (
    <div className="grid min-h-screen grid-cols-1 bg-page lg:grid-cols-[1.05fr_0.95fr]">
      <LoginBrandPanel />
      <LoginFormPanel register={register} errors={errors} pending={login.isPending} handleSubmit={handleSubmit} onSubmit={onSubmit} />
    </div>
  );
}
