'use client';
import React, { useEffect, useState } from 'react';

const API = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:4000/api/v1';

export default function AdminDashboardPage() {
  const [token, setToken] = useState('');
  const [email, setEmail] = useState('admin@campusconnect.demo');
  const [password, setPassword] = useState('');
  const [metrics, setMetrics] = useState<any>(null);
  const [invites, setInvites] = useState<any[]>([]);
  const [maxUses, setMaxUses] = useState('5');
  const [disputeId, setDisputeId] = useState('');
  const [disputeOutcome, setDisputeOutcome] = useState('RESOLVED_PROVIDER_DEFAULT');
  const [disputeReason, setDisputeReason] = useState('');
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const authHeaders = { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` };

  const loadData = async (tok: string) => {
    const hdr = { Authorization: `Bearer ${tok}` };
    const [m, inv]: [any, any] = await Promise.all([
      fetch(`${API}/admin/metrics`, { headers: hdr }).then((r) => r.json()),
      fetch(`${API}/admin/invitations`, { headers: hdr }).then((r) => r.json()),
    ]);
    setMetrics(m);
    setInvites(inv.items || []);
  };

  const loginAdmin = async () => {
    setError(null);
    const res = await fetch(`${API}/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
    });
    const data: any = await res.json();
    if (!res.ok) return setError(data.detail || 'Login failed');
    setToken(data.token);
  };

  useEffect(() => {
    if (token) loadData(token).catch((e) => setError(e.message));
  }, [token]);

  const issueInvite = async () => {
    const res = await fetch(`${API}/admin/invitations`, {
      method: 'POST',
      headers: authHeaders,
      body: JSON.stringify({ maxUses: Number(maxUses) || 1, expiresInHours: 168 }),
    });
    const data: any = await res.json();
    if (res.ok) {
      setStatusMsg(`Issued invite code: ${data.code}`);
      loadData(token);
    } else {
      setError(data.detail || 'Failed to create invite');
    }
  };

  const resolveDispute = async () => {
    const res = await fetch(`${API}/admin/disputes/${disputeId}/resolve`, {
      method: 'POST',
      headers: authHeaders,
      body: JSON.stringify({
        outcome: disputeOutcome,
        resolutionReason: disputeReason,
        idempotencyKey: `admin-disp-${disputeId}-${Date.now()}`,
      }),
    });
    const data: any = await res.json();
    if (res.ok) {
      setStatusMsg(`Dispute resolved: ${data.status}`);
      loadData(token);
    } else {
      setError(data.detail || 'Dispute resolution failed');
    }
  };

  return (
    <main style={{ fontFamily: 'system-ui, sans-serif', maxWidth: 1020, margin: '36px auto', padding: 20 }}>
      <h1 style={{ color: '#4F46E5' }}>CampusConnect Admin Console (V3.0)</h1>
      <p style={{ color: '#475569' }}>Database-derived marketplace metrics, invitation issuance, ledger reconciliation &amp; dispute resolution.</p>

      {!token ? (
        <div style={{ display: 'flex', gap: 8, marginTop: 20 }}>
          <input value={email} onChange={(e) => setEmail(e.target.value)} placeholder="Admin Email" style={{ padding: 8 }} />
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Admin Password" style={{ padding: 8 }} />
          <button onClick={loginAdmin} style={{ background: '#4F46E5', color: '#fff', border: 0, padding: '8px 16px', borderRadius: 6 }}>
            Sign In
          </button>
        </div>
      ) : (
        <>
          {metrics && (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 14, marginTop: 20 }}>
              {[
                ['Registered Students', metrics.totalRegisteredUsers],
                ['Verified Students', metrics.verifiedUsers],
                ['Active Open Requests', metrics.activeServiceRequests],
                ['Completed Services', metrics.completedServices],
                ['Confirmed Defaults', metrics.confirmedDefaults],
                ['Unresolved Disputes', metrics.unresolvedDisputes],
                ['Provider Earnings (Sim)', `₹${(metrics.simulatedProviderEarningsPaise / 100).toFixed(2)}`],
                ['Default Allocations (Sim)', `₹${(metrics.simulatedDefaultAllocationsPaise / 100).toFixed(2)}`],
                ['Ledger Balanced', metrics.ledgerReconciliation?.balanced ? 'YES (Debits == Credits)' : 'MISMATCH'],
              ].map(([label, val]) => (
                <div key={String(label)} style={{ border: '1px solid #E2E8F0', borderRadius: 10, padding: 14 }}>
                  <div style={{ fontSize: 12, color: '#64748B' }}>{label}</div>
                  <div style={{ fontSize: 20, fontWeight: 700, marginTop: 4 }}>{String(val)}</div>
                </div>
              ))}
            </div>
          )}

          <section style={{ marginTop: 28, padding: 16, border: '1px solid #E2E8F0', borderRadius: 10 }}>
            <h2 style={{ marginTop: 0 }}>Demonstration Invitation Issuance</h2>
            <div style={{ display: 'flex', gap: 8, marginBottom: 12 }}>
              <input value={maxUses} onChange={(e) => setMaxUses(e.target.value)} placeholder="Max uses" style={{ padding: 8, width: 100 }} />
              <button onClick={issueInvite} style={{ background: '#4F46E5', color: '#fff', border: 0, padding: '8px 14px', borderRadius: 6 }}>
                Generate Invite Code
              </button>
            </div>
            <ul style={{ fontSize: 13, color: '#334155' }}>
              {invites.map((i) => (
                <li key={i.code}><strong>{i.code}</strong> — Used {i.used_count}/{i.max_uses} (Expires: {i.expires_at})</li>
              ))}
            </ul>
          </section>

          <section style={{ marginTop: 20, padding: 16, border: '1px solid #E2E8F0', borderRadius: 10 }}>
            <h2 style={{ marginTop: 0 }}>Dispute Resolution</h2>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <input value={disputeId} onChange={(e) => setDisputeId(e.target.value)} placeholder="Dispute UUID" style={{ padding: 8, width: 240 }} />
              <select value={disputeOutcome} onChange={(e) => setDisputeOutcome(e.target.value)} style={{ padding: 8 }}>
                <option value="RESOLVED_PROVIDER_DEFAULT">RESOLVED_PROVIDER_DEFAULT</option>
                <option value="RESOLVED_SUCCESS">RESOLVED_SUCCESS</option>
                <option value="RESOLVED_NO_FAULT">RESOLVED_NO_FAULT</option>
              </select>
              <input value={disputeReason} onChange={(e) => setDisputeReason(e.target.value)} placeholder="Audit resolution reason" style={{ padding: 8, flex: 1 }} />
              <button onClick={resolveDispute} style={{ background: '#DC2626', color: '#fff', border: 0, padding: '8px 14px', borderRadius: 6 }}>
                Resolve
              </button>
            </div>
          </section>
        </>
      )}
      {statusMsg && <p style={{ color: '#059669', fontWeight: 600 }}>{statusMsg}</p>}
      {error && <p style={{ color: '#DC2626', fontWeight: 600 }}>{error}</p>}
    </main>
  );
}
