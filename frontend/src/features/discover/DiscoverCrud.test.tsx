import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  useCreateTheme,
  useCreateWatchlistGroup,
  useDeleteWatchlistGroup,
  useAddThemeMember,
  useRemoveThemeMember,
  useThemeMembers,
  useUpdateTheme,
  useUpdateWatchlistGroup,
} from "@/api/hooks/discover";
import { ThemeEditorDialog, ThemeMembersDialog } from "./ThemeDialogs";
import { DeleteGroupDialog, GroupEditorDialog } from "./GroupDialogs";

vi.mock("@/api/hooks/discover", () => ({
  useCreateTheme: vi.fn(),
  useUpdateTheme: vi.fn(),
  useCreateWatchlistGroup: vi.fn(),
  useUpdateWatchlistGroup: vi.fn(),
  useDeleteWatchlistGroup: vi.fn(),
  useThemeMembers: vi.fn(),
  useAddThemeMember: vi.fn(),
  useRemoveThemeMember: vi.fn(),
}));

vi.mock("@/api/hooks/watchlist", () => ({ useAddThemeMembersToPool: vi.fn() }));
vi.mock("@/app/auth", () => ({ useAuth: vi.fn() }));

const createTheme = vi.fn();
const updateTheme = vi.fn();
const createGroup = vi.fn();
const updateGroup = vi.fn();
const deleteGroup = vi.fn();
const addMember = vi.fn();
const removeMember = vi.fn();

describe("发现域 CRUD 表单", () => {
  beforeEach(() => {
    for (const fn of [createTheme, updateTheme, createGroup, updateGroup, deleteGroup, addMember, removeMember]) fn.mockReset();
    vi.mocked(useCreateTheme).mockReturnValue({ isPending: false, mutate: createTheme } as never);
    vi.mocked(useUpdateTheme).mockReturnValue({ isPending: false, mutate: updateTheme } as never);
    vi.mocked(useCreateWatchlistGroup).mockReturnValue({ isPending: false, mutate: createGroup } as never);
    vi.mocked(useUpdateWatchlistGroup).mockReturnValue({ isPending: false, mutate: updateGroup } as never);
    vi.mocked(useDeleteWatchlistGroup).mockReturnValue({ isPending: false, mutate: deleteGroup } as never);
    vi.mocked(useThemeMembers).mockReturnValue({ data: [{ id: 1, theme_id: 3, ts_code: "600519.SH", stock_name: "贵州茅台", weight: null, source: "MANUAL", note: null }], isPending: false, isError: false, error: null, isFetching: false, refetch: vi.fn() } as never);
    vi.mocked(useAddThemeMember).mockReturnValue({ isPending: false, mutate: addMember } as never);
    vi.mocked(useRemoveThemeMember).mockReturnValue({ isPending: false, mutate: removeMember } as never);
  });

  it("主题创建/编辑均先填表再明确确认", () => {
    const created = render(<ThemeEditorDialog open onOpenChange={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("主题名称"), { target: { value: "机器人" } });
    expect(createTheme).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认创建" }));
    expect(createTheme).toHaveBeenCalledWith(expect.objectContaining({ name: "机器人", kind: "USER", status: "ACTIVE" }), expect.any(Object));
    created.unmount();

    render(<ThemeEditorDialog theme={{ id: 3, name: "高股息", category: "策略", kind: "USER", sort_order: 10, members: [] }} open onOpenChange={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("主题名称"), { target: { value: "稳定高股息" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    expect(updateTheme).toHaveBeenCalledWith({ id: 3, patch: expect.objectContaining({ name: "稳定高股息" }) }, expect.any(Object));
  });

  it("分组创建/编辑/删除走真实形且删除二次确认", () => {
    const created = render(<GroupEditorDialog open onOpenChange={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("分组名称"), { target: { value: "事件跟踪" } });
    fireEvent.click(screen.getByRole("button", { name: "确认创建" }));
    expect(createGroup).toHaveBeenCalledWith(expect.objectContaining({ name: "事件跟踪", kind: "CUSTOM", status: "ACTIVE" }), expect.any(Object));
    created.unmount();

    const group = { id: 8, name: "旧分组", kind: "CUSTOM", theme_id: null, description: null, sort_order: 100, status: "ACTIVE" };
    const edited = render(<GroupEditorDialog group={group} open onOpenChange={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("分组名称"), { target: { value: "新分组" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    expect(updateGroup).toHaveBeenCalledWith({ id: 8, patch: expect.objectContaining({ name: "新分组" }) }, expect.any(Object));
    edited.unmount();

    render(<DeleteGroupDialog group={group} open onOpenChange={vi.fn()} />);
    expect(deleteGroup).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
    expect(deleteGroup).toHaveBeenCalledWith(8, expect.any(Object));
  });

  it("普通主题成员添加/移除都经确认", () => {
    render(<ThemeMembersDialog theme={{ id: 3, name: "高股息", kind: "USER", members: [] }} open onOpenChange={vi.fn()} />);
    fireEvent.change(screen.getByPlaceholderText("600519.SH"), { target: { value: "000001.sz" } });
    expect(addMember).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认添加" }));
    expect(addMember).toHaveBeenCalledWith(expect.objectContaining({ ts_code: "000001.SZ", source: "MANUAL" }), expect.any(Object));
    fireEvent.click(screen.getByRole("button", { name: "移除" }));
    expect(removeMember).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认移除" }));
    expect(removeMember).toHaveBeenCalledWith("600519.SH", expect.any(Object));
  });
});
