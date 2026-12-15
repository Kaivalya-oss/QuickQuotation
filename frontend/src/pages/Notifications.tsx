import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { Notification } from "../api/types";
import { when } from "../components/format";
import { Empty, PageHeader } from "../components/ui";

export function Notifications() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const list = useQuery({ queryKey: ["notifications"],
    queryFn: () => api<{ items: Notification[]; unread: number }>("/api/v1/notifications?limit=100") });
  const refresh = () => qc.invalidateQueries({ queryKey: ["notifications"] });
  const read = useMutation({ mutationFn: (id: string) => api(`/api/v1/notifications/${id}/read`, { method: "POST" }), onSuccess: refresh });
  const readAll = useMutation({ mutationFn: () => api("/api/v1/notifications/read-all", { method: "POST" }), onSuccess: refresh });

  // Links from the server are app paths; only follow ones that stay inside this app.
  const open = (n: Notification) => {
    if (!n.read_at) read.mutate(n.id);
    if (n.link && n.link.startsWith("/") && !n.link.startsWith("//")) navigate(n.link.replace("/settings/subscription", "/settings?tab=subscription"));
  };
  return (
    <div className="stack">
      <PageHeader title="Notifications">
        {!!list.data?.unread && <button onClick={() => readAll.mutate()}>Mark all read</button>}
      </PageHeader>
      <section className="card">
        {list.data?.items.length ? (
          <ul className="timeline">{list.data.items.map((n) => (
            <li key={n.id}>
              <button className="link" onClick={() => open(n)}>
                {n.read_at ? n.title : <strong>{n.title}</strong>}
              </button>
              <span className="muted small"> · {when(n.created_at)}</span>
              {n.body && <div className="small muted">{n.body}</div>}
            </li>
          ))}</ul>
        ) : <Empty>{list.isLoading ? "Loading…" : "You're all caught up."}</Empty>}
      </section>
    </div>
  );
}
