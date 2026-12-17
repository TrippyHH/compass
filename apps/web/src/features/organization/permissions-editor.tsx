"use client";
import { useEffect, useRef, useState } from "react";
import type {
  BindingDto,
  ListPage,
  MemberDto,
  PermissionsDto,
  WorkspaceDto,
} from "@/contracts/web";
import {
  PERMISSION_CATALOG,
  DEFAULT_TEMPLATES,
  isPlatformGrant,
  type Permission,
} from "@/contracts/authorization";
import { useDocumentSession } from "@/components/shell/session-boundary";
import { Modal } from "@/components/ui/dialog";

export function PermissionsEditor({
  member,
  isPlatformAdmin,
  tenantId,
  onClose,
}: {
  member: MemberDto;
  isPlatformAdmin: boolean;
  tenantId: string;
  onClose: () => void;
}) {
  const api = useDocumentSession();
  const [spaces, setSpaces] = useState<WorkspaceDto[]>([]),
    [scope, setScope] = useState(""),
    [value, setValue] = useState<PermissionsDto | null>(null),
    [binding, setBinding] = useState<BindingDto | null>(null),
    [keys, setKeys] = useState<Permission[]>([]),
    [template, setTemplate] = useState("viewer"),
    [appliedTemplate, setAppliedTemplate] = useState<string | null>(null),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [confirming, setConfirming] = useState(false);
  const scopeInput = useRef<HTMLSelectElement>(null),
    feedback = useRef<HTMLDivElement>(null),
    sequence = useRef(0),
    createId = useRef(crypto.randomUUID());
  async function load(workspaceId: string, preserveDraft = false) {
    const seq = ++sequence.current;
    setBusy(true);
    setError("");
    setConfirming(false);
    try {
      const tenant = await api.request<PermissionsDto>(
        `tenants/${tenantId}/members/${member.id}/permissions`,
      );
      let next = tenant,
        assignment: BindingDto | null = null;
      if (workspaceId) {
        const found = await api.request<ListPage<BindingDto>>(
          `tenants/${tenantId}/workspaces/${workspaceId}/members?limit=100&q=${encodeURIComponent(member.loginName)}`,
        );
        assignment = found.items.find((row) => row.tenantMemberId === member.id) ?? null;
        if (assignment)
          next = await api.request<PermissionsDto>(
            `tenants/${tenantId}/workspaces/${workspaceId}/members/${assignment.id}/permissions`,
          );
        else
          next = {
            ...tenant,
            scope: { tenantId, workspaceId },
            templateKey: "viewer",
            directPermissionKeys: [],
            inheritedPermissionKeys: tenant.directPermissionKeys.filter((key) =>
              PERMISSION_CATALOG.find((p) => p.id === key)?.scopes.includes("workspace"),
            ),
            effectivePermissionKeys: [],
            version: tenant.version,
          };
      }
      if (seq !== sequence.current) return;
      setValue(next);
      setBinding(assignment);
      if (!preserveDraft) {
        setKeys(next.directPermissionKeys);
        setTemplate(next.templateKey in DEFAULT_TEMPLATES ? next.templateKey : "viewer");
        setAppliedTemplate(null);
      } else if (!isPlatformAdmin) {
        setKeys((previous) => [
          ...previous.filter((key) => !isPlatformGrant(key)),
          ...next.directPermissionKeys.filter(isPlatformGrant),
        ]);
      }
      setBusy(false);
    } catch (e) {
      if (seq === sequence.current) {
        setError(e instanceof Error ? e.message : "无法读取权限。");
        setBusy(false);
      }
    }
  }
  useEffect(() => {
    let alive = true;
    async function initial() {
      try {
        const all: WorkspaceDto[] = [];
        let page = 1,
          total = 0;
        do {
          const result = await api.request<ListPage<WorkspaceDto>>(
            `tenants/${tenantId}/workspaces?limit=100&page=${page++}`,
          );
          all.push(...result.items);
          total = result.total;
        } while (all.length < total && alive);
        if (alive) {
          setSpaces(all);
          await load("");
        }
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : "无法读取空间。");
      }
    }
    void initial();
    return () => {
      alive = false;
    };
    // This editor is mounted with a stable member and tenant, and unmounted on document retirement.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, tenantId, member.id]);
  useEffect(() => {
    if (confirming || error) feedback.current?.focus();
  }, [confirming, error]);
  const visible = PERMISSION_CATALOG.filter(
    (p) =>
      (p.personalGrantable || isPlatformGrant(p.id)) &&
      p.scopes.includes(scope ? "workspace" : "tenant") &&
      (p.id !== "module.admin.quality" || value?.directPermissionKeys.includes(p.id)),
  );
  const active =
    value?.targetStatus === "active" && spaces.find((w) => w.id === scope)?.status === "active";
  const editable = value && (value.editable || (!!scope && isPlatformAdmin));
  const hasRegularKeys = keys.some((key) => !isPlatformGrant(key));
  const added = keys.filter((key) => !value?.directPermissionKeys.includes(key)),
    removed = (value?.directPermissionKeys ?? []).filter((key) => !keys.includes(key));
  function label(key: Permission) {
    return PERMISSION_CATALOG.find((p) => p.id === key)?.label ?? key;
  }
  function close() {
    if (!api.dirty || confirm("放弃未保存的权限修改？")) {
      api.setDirty(false);
      onClose();
    }
  }
  async function save() {
    if (!value || busy) return;
    setBusy(true);
    setError("");
    try {
      if (scope && !binding)
        await api.request(`tenants/${tenantId}/workspaces/${scope}/members`, "POST", {
          id: createId.current,
          tenantMemberId: member.id,
          roleKey: hasRegularKeys && appliedTemplate ? appliedTemplate : "viewer",
          permissionKeys: keys,
          expectedAuthzVersion: value.authzVersion,
        });
      else if (
        scope &&
        binding &&
        value.editable &&
        hasRegularKeys &&
        appliedTemplate &&
        appliedTemplate !== value.templateKey
      )
        await api.request(
          `tenants/${tenantId}/workspaces/${scope}/members/${binding.id}`,
          "PATCH",
          {
            roleKey: appliedTemplate,
            permissionKeys: keys,
            expectedVersion: value.version,
            expectedAuthzVersion: value.authzVersion,
          },
        );
      else
        await api.request(
          `tenants/${tenantId}/${scope ? `workspaces/${scope}/members/${binding!.id}` : `members/${member.id}`}/permissions`,
          "PUT",
          {
            permissionKeys: keys,
            expectedVersion: value.version,
            expectedAuthzVersion: value.authzVersion,
          },
        );
      api.setDirty(false);
      api.reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败，请重试。");
      setBusy(false);
      setConfirming(false);
    }
  }
  return (
    <Modal
      open
      placement="right"
      initialFocus={scopeInput}
      busy={busy}
      title={`配置个人权限 · ${member.displayName}`}
      description="租户权限适用于全部空间。工作区权限与租户授予合并。"
      onClose={close}
      footer={
        <div className="actions w-full">
          <button className="secondary" disabled={busy} onClick={close}>
            取消
          </button>
          {editable && (
            <button
              disabled={busy || (!added.length && !removed.length)}
              onClick={() => {
                setError("");
                if (confirming) void save();
                else setConfirming(true);
              }}
            >
              {busy ? "处理中…" : confirming ? "确认保存" : "核对变更"}
            </button>
          )}
        </div>
      }
    >
      <div data-editor>
        <div className="form-grid">
          <label>
            配置范围
            <select
              ref={scopeInput}
              data-editor-ignore
              value={scope}
              disabled={busy}
              onChange={(event) => {
                if (api.dirty && !confirm("切换范围将放弃当前草稿，是否继续？")) return;
                api.setDirty(false);
                setScope(event.target.value);
                setValue(null);
                createId.current = crypto.randomUUID();
                void load(event.target.value);
              }}
            >
              <option value="">整个租户</option>
              {spaces.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                  {w.status === "archived" ? "（已归档）" : ""}
                </option>
              ))}
            </select>
          </label>
          <div className="permission-summary">
            <strong>
              {member.roleKey === "admin" ? "租户管理员" : `${keys.length} 项直接权限`}
            </strong>
            <small>
              状态：
              {!value
                ? "读取中"
                : value.targetStatus === "active"
                  ? "已启用"
                  : value.targetStatus === "archived"
                    ? "已归档"
                    : "已停用"}
            </small>
          </div>
        </div>
        {value && !value.editable && (
          <p className="notice">
            租户管理员具备常规管理权限。平台管理员可选择工作区，配置 EvalOps 管理权限。
          </p>
        )}
        {value?.editable && (
          <div className="template-row">
            <label>
              使用默认模板
              <select
                disabled={busy}
                value={template}
                onChange={(e) => setTemplate(e.target.value)}
              >
                <option value="analyst">分析师</option>
                <option value="viewer">查看者</option>
                <option value="auditor">审计员</option>
              </select>
            </label>
            <button
              className="secondary"
              disabled={busy}
              onClick={() => {
                setKeys([
                  ...DEFAULT_TEMPLATES[template as keyof typeof DEFAULT_TEMPLATES],
                  ...keys.filter(isPlatformGrant),
                ]);
                setAppliedTemplate(template);
                api.setDirty(true);
                setConfirming(false);
              }}
            >
              填入草稿
            </button>
            <button
              className="secondary"
              disabled={busy}
              onClick={() => {
                setKeys(keys.filter(isPlatformGrant));
                setAppliedTemplate(null);
                api.setDirty(true);
                setConfirming(false);
              }}
            >
              清空本范围常规权限
            </button>
          </div>
        )}
        {value && (
          <>
            <h3>直接授予</h3>
            <div className="permission-grid">
              {visible.map((permission) => (
                <label className="check-field" key={permission.id}>
                  <input
                    type="checkbox"
                    checked={keys.includes(permission.id)}
                    disabled={
                      busy ||
                      (isPlatformGrant(permission.id)
                        ? !isPlatformAdmin ||
                          (!active && !value.directPermissionKeys.includes(permission.id))
                        : !value.editable)
                    }
                    onChange={(e) => {
                      setKeys((previous) =>
                        e.target.checked
                          ? [...previous, permission.id]
                          : previous.filter((key) => key !== permission.id),
                      );
                      api.setDirty(true);
                      setConfirming(false);
                    }}
                  />
                  <span>
                    {permission.label}
                    <small>{permission.id}</small>
                    {isPlatformGrant(permission.id) && <small>仅平台管理员可授予或收回</small>}
                  </span>
                </label>
              ))}
            </div>
            {scope && (
              <section className="permission-inherited">
                <h3>租户继承 · 只读</h3>
                {value.inheritedPermissionKeys.length ? (
                  <div className="chips">
                    {value.inheritedPermissionKeys.map((key) => (
                      <span className="chip" key={key}>
                        {label(key)}
                      </span>
                    ))}
                  </div>
                ) : (
                  <p className="muted">无租户继承权限</p>
                )}
              </section>
            )}
            <p className="muted">
              {scope
                ? "EvalOps 管理允许查看本工作区的团队提问摘要和评测样本。套用模板或清空常规权限会保留这一项的选择。"
                : "模板只填入当前草稿，成员的权限配置独立保存。"}
              {scope && !active && "请先启用账号、成员和工作区，再新增 EvalOps 管理权限。"}
            </p>
          </>
        )}
        {error && (
          <div className="error" role="alert" ref={feedback} tabIndex={-1}>
            <p>{error}</p>
            <button className="secondary" onClick={() => void load(scope, !!value)}>
              重新读取并核对
            </button>
            <p>当前草稿保留在此页面。若访问权限已变化，页面将清理并重新加载。</p>
          </div>
        )}
        {confirming && (
          <div className="confirm-panel" ref={feedback} tabIndex={-1}>
            <h3>确认权限变更</h3>
            <p>
              {member.displayName} · {spaces.find((w) => w.id === scope)?.name ?? "整个租户"}
            </p>
            <p>新增：{added.map(label).join("、") || "无"}</p>
            <p>移除：{removed.map(label).join("、") || "无"}</p>
            <p>保存后按当前清单生效；停用成员的配置在恢复资格后生效。</p>
          </div>
        )}
      </div>
    </Modal>
  );
}
