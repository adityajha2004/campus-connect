'use client';

import React, { useCallback, useEffect, useState } from 'react';

const API = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:4000/api/v1';

type AdminTab = 'overview' | 'invitations' | 'users' | 'catalog' | 'marketplace' | 'disputes' | 'moderation';

export default function AdminDashboardPage() {
  const [token, setToken] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [tab, setTab] = useState<AdminTab>('overview');
  const [loading, setLoading] = useState(false);

  const [metrics, setMetrics] = useState<any>(null);
  const [reconciliation, setReconciliation] = useState<any>(null);
  const [invites, setInvites] = useState<any[]>([]);
  const [users, setUsers] = useState<any[]>([]);
  const [colleges, setColleges] = useState<any[]>([]);
  const [categories, setCategories] = useState<any[]>([]);
  const [tasks, setTasks] = useState<any[]>([]);
  const [orders, setOrders] = useState<any[]>([]);
  const [disputes, setDisputes] = useState<any[]>([]);
  const [reports, setReports] = useState<any[]>([]);
  const [reviews, setReviews] = useState<any[]>([]);
  const [auditLogs, setAuditLogs] = useState<any[]>([]);

  const [inviteCodeInput, setInviteCodeInput] = useState('');
  const [maxUses, setMaxUses] = useState('10');
  const [userSearch, setUserSearch] = useState('');
  const [adminActionReason, setAdminActionReason] = useState('');
  const [selectedOrderRecon, setSelectedOrderRecon] = useState<any>(null);
  const [selectedTaskPriceHistory, setSelectedTaskPriceHistory] = useState<{ taskId: string; items: any[] } | null>(null);

  const [disputeId, setDisputeId] = useState('');
  const [disputeOutcome, setDisputeOutcome] = useState('RESOLVED_PROVIDER_DEFAULT');
  const [disputeReason, setDisputeReason] = useState('');

  const [newCollegeName, setNewCollegeName] = useState('');
  const [newCollegeShort, setNewCollegeShort] = useState('');
  const [newCollegeCity, setNewCollegeCity] = useState('');
  const [newCollegeState, setNewCollegeState] = useState('');

  const [newCatSlug, setNewCatSlug] = useState('');
  const [newCatName, setNewCatName] = useState('');
  const [newCatDesc, setNewCatDesc] = useState('');

  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const apiCall = useCallback(
    async (path: string, options: RequestInit = {}, overrideToken?: string) => {
      const tok = overrideToken ?? token;
      const res = await fetch(`${API}${path}`, {
        ...options,
        headers: {
          'Content-Type': 'application/json',
          ...(tok ? { Authorization: `Bearer ${tok}` } : {}),
          ...(options.headers as Record<string, string>),
        },
      });
      const text = await res.text();
      const data: any = text ? JSON.parse(text) : null;
      if (!res.ok) {
        throw new Error(data?.error?.message || data?.detail?.message || data?.detail || `HTTP ${res.status}`);
      }
      return data;
    },
    [token],
  );

  const loadAll = useCallback(
    async (tok?: string) => {
      setLoading(true);
      setError(null);
      try {
        const [m, rec, inv, usr, col, cat, tsk, ord, disp, rep, rev, aud] = await Promise.all([
          apiCall('/admin/metrics', {}, tok),
          apiCall('/admin/reconciliation', {}, tok),
          apiCall('/admin/invitations', {}, tok),
          apiCall('/admin/users', {}, tok),
          apiCall('/admin/colleges', {}, tok),
          apiCall('/admin/categories', {}, tok),
          apiCall('/admin/tasks', {}, tok),
          apiCall('/admin/orders', {}, tok),
          apiCall('/admin/disputes', {}, tok),
          apiCall('/admin/reports', {}, tok),
          apiCall('/admin/reviews', {}, tok),
          apiCall('/admin/audit-logs?limit=30', {}, tok),
        ]);
        setMetrics(m);
        setReconciliation(rec);
        setInvites(inv.items || []);
        setUsers(usr.items || []);
        setColleges(col.items || []);
        setCategories(cat.items || []);
        setTasks(tsk.items || []);
        setOrders(ord.items || []);
        setDisputes(disp.items || []);
        setReports(rep.items || []);
        setReviews(rev.items || []);
        setAuditLogs(aud.items || []);
      } catch (e: any) {
        setError(e.message);
      } finally {
        setLoading(false);
      }
    },
    [apiCall],
  );

  useEffect(() => {
    if (typeof window !== 'undefined') {
      const saved = window.sessionStorage.getItem('cc_admin_token');
      if (saved) setToken(saved);
    }
  }, []);

  useEffect(() => {
    if (token) loadAll(token);
  }, [token, loadAll]);

  const loginAdmin = async () => {
    setError(null);
    setStatusMsg(null);
    try {
      const data: any = await apiCall(
        '/auth/login',
        { method: 'POST', body: JSON.stringify({ email: email.trim(), password }) },
        '',
      );
      if (data.role !== 'ADMIN') {
        throw new Error('Administrator privileges required for this portal.');
      }
      if (typeof window !== 'undefined') {
        window.sessionStorage.setItem('cc_admin_token', data.accessToken || data.token);
      }
      setToken(data.accessToken || data.token);
    } catch (e: any) {
      setError(e.message);
    }
  };

  const logoutAdmin = async () => {
    try {
      await apiCall('/auth/logout', { method: 'POST', body: JSON.stringify({}) });
    } catch {}
    if (typeof window !== 'undefined') {
      window.sessionStorage.removeItem('cc_admin_token');
    }
    setToken('');
    setMetrics(null);
  };

  const runAction = async (fn: () => Promise<string>) => {
    setError(null);
    setStatusMsg(null);
    try {
      const msg = await fn();
      setStatusMsg(msg);
      await loadAll();
    } catch (e: any) {
      setError(e.message);
    }
  };

  const inr = (paise: number) => `₹${((paise || 0) / 100).toFixed(2)}`;

  if (!token) {
    return (
      <main style={{ maxWidth: 460, margin: '72px auto', padding: 24, background: '#fff', borderRadius: 12, border: '1px solid #E2E8F0' }}>
        <h1 style={{ color: '#4F46E5', marginTop: 0 }}>CampusConnect Admin Console</h1>
        <p style={{ color: '#475569', fontSize: 14 }}>
          Authorized operations portal for invitations, synthetic verification, ledger reconciliation, and dispute resolution.
        </p>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <input
            aria-label="Admin Email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="Admin Email"
            style={{ padding: 10, borderRadius: 8, border: '1px solid #CBD5E1' }}
          />
          <input
            aria-label="Admin Password"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Admin Password"
            style={{ padding: 10, borderRadius: 8, border: '1px solid #CBD5E1' }}
          />
          <button
            onClick={loginAdmin}
            style={{ background: '#4F46E5', color: '#fff', border: 0, padding: '11px 16px', borderRadius: 8, fontWeight: 700, cursor: 'pointer' }}
          >
            Sign In
          </button>
          {error && <p style={{ color: '#DC2626', margin: 0, fontWeight: 600 }}>{error}</p>}
        </div>
      </main>
    );
  }

  return (
    <main style={{ maxWidth: 1180, margin: '24px auto', padding: 20 }}>
      <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 18 }}>
        <div>
          <h1 style={{ color: '#4F46E5', margin: 0 }}>CampusConnect Admin Console</h1>
          <p style={{ color: '#475569', margin: '4px 0 0 0', fontSize: 13 }}>
            Authoritative PostgreSQL ledger, moderation, invitations &amp; dispute oversight (100% simulated balances).
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button onClick={() => loadAll()} style={btnSecondary}>{loading ? 'Refreshing...' : 'Refresh'}</button>
          <button onClick={logoutAdmin} style={btnDanger}>Sign Out</button>
        </div>
      </header>

      <nav style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 18 }}>
        {(
          [
            ['overview', 'Overview & Ledger'],
            ['invitations', 'Invitations'],
            ['users', 'Users & Verification'],
            ['catalog', 'Colleges & Categories'],
            ['marketplace', 'Tasks & Orders'],
            ['disputes', 'Disputes'],
            ['moderation', 'Reports, Reviews & Audit'],
          ] as Array<[AdminTab, string]>
        ).map(([key, label]) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            style={{
              padding: '8px 14px',
              borderRadius: 8,
              border: '1px solid #CBD5E1',
              background: tab === key ? '#4F46E5' : '#fff',
              color: tab === key ? '#fff' : '#0F172A',
              fontWeight: 600,
              cursor: 'pointer',
            }}
          >
            {label}
          </button>
        ))}
      </nav>

      {statusMsg && <div style={{ padding: 12, background: '#ECFDF5', color: '#065F46', borderRadius: 8, marginBottom: 14, fontWeight: 600 }}>{statusMsg}</div>}
      {error && <div style={{ padding: 12, background: '#FEF2F2', color: '#991B1B', borderRadius: 8, marginBottom: 14, fontWeight: 600 }}>{error}</div>}

      {tab === 'overview' && metrics && (
        <>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(210px, 1fr))', gap: 12 }}>
            {[
              ['Registered Students', metrics.totalRegisteredUsers],
              ['Verified Students', metrics.verifiedUsers],
              ['Pending Verifications', metrics.pendingVerifications],
              ['Active Open Requests', metrics.activeServiceRequests],
              ['Total Orders', metrics.acceptedRequests],
              ['Completed Services', metrics.completedServices],
              ['Confirmed Defaults', metrics.confirmedDefaults],
              ['Unresolved Disputes', metrics.unresolvedDisputes],
              ['Open Reports', metrics.openReports],
              ['Provider Earnings (Sim)', inr(metrics.simulatedProviderEarningsPaise)],
              ['Outstanding Deposits (Sim)', inr(metrics.outstandingSimulatedDepositsPaise)],
              ['Ledger Balanced', reconciliation?.balanced ? 'YES (Debits == Credits)' : 'MISMATCH'],
            ].map(([label, val]) => (
              <div key={String(label)} style={cardStyle}>
                <div style={{ fontSize: 12, color: '#64748B' }}>{label}</div>
                <div style={{ fontSize: 20, fontWeight: 700, marginTop: 4 }}>{String(val)}</div>
              </div>
            ))}
          </div>

          {reconciliation && (
            <section style={{ ...cardStyle, marginTop: 18 }}>
              <h2 style={{ marginTop: 0 }}>Authoritative Double-Entry Reconciliation</h2>
              <p style={{ fontSize: 13 }}>
                Total Debits: <strong>{inr(reconciliation.totalDebitsPaise)}</strong> | Total Credits:{' '}
                <strong>{inr(reconciliation.totalCreditsPaise)}</strong> | Unbalanced Groups:{' '}
                {reconciliation.unbalancedTransactionGroups?.length || 0} | Mismatched Accounts:{' '}
                {reconciliation.mismatchedAccounts?.length || 0} | Negative Non-Faucet:{' '}
                {reconciliation.negativeNonFaucetAccounts?.length || 0} | Terminal Non-Zero Escrows:{' '}
                {reconciliation.terminalNonZeroEscrows?.length || 0}
              </p>
              <div style={{ display: 'flex', gap: 10 }}>
                <button
                  style={btnPrimary}
                  onClick={() =>
                    runAction(async () => {
                      const r = await apiCall('/admin/workers/run-expiry', { method: 'POST' });
                      return `Expiry worker completed: ${JSON.stringify(r)}`;
                    })
                  }
                >
                  Run Expiration Worker
                </button>
                <button
                  style={btnSecondary}
                  onClick={() =>
                    runAction(async () => {
                      const r = await apiCall('/admin/workers/run-outbox', { method: 'POST' });
                      return `Outbox worker completed: ${JSON.stringify(r)}`;
                    })
                  }
                >
                  Flush Outbox Queue
                </button>
              </div>
            </section>
          )}
        </>
      )}

      {tab === 'invitations' && (
        <section style={cardStyle}>
          <h2 style={{ marginTop: 0 }}>Demonstration Invitation Issuance</h2>
          <div style={{ display: 'flex', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
            <input value={inviteCodeInput} onChange={(e) => setInviteCodeInput(e.target.value)} placeholder="Optional custom code" style={inputStyle} />
            <input value={maxUses} onChange={(e) => setMaxUses(e.target.value)} placeholder="Max uses" style={{ ...inputStyle, width: 100 }} />
            <button
              style={btnPrimary}
              onClick={() =>
                runAction(async () => {
                  const res = await apiCall('/admin/invitations', {
                    method: 'POST',
                    body: JSON.stringify({
                      code: inviteCodeInput.trim() || undefined,
                      maxUses: Number(maxUses) || 1,
                      expiresInHours: 168,
                    }),
                  });
                  setInviteCodeInput('');
                  return `Issued invite code: ${res.code}`;
                })
              }
            >
              Generate Invite Code
            </button>
          </div>
          <table style={tableStyle}>
            <thead>
              <tr>
                <th style={thStyle}>Code</th>
                <th style={thStyle}>Usage</th>
                <th style={thStyle}>Expires</th>
                <th style={thStyle}>Status</th>
                <th style={thStyle}>Action</th>
              </tr>
            </thead>
            <tbody>
              {invites.map((i) => (
                <tr key={i.code}>
                  <td style={tdStyle}><strong>{i.code}</strong></td>
                  <td style={tdStyle}>{i.usedCount} / {i.maxUses}</td>
                  <td style={tdStyle}>{new Date(i.expiresAt).toLocaleString()}</td>
                  <td style={tdStyle}>{i.isActive ? 'ACTIVE' : 'REVOKED'}</td>
                  <td style={tdStyle}>
                    {i.isActive && (
                      <button
                        style={btnDanger}
                        onClick={() =>
                          runAction(async () => {
                            await apiCall(`/admin/invitations/${encodeURIComponent(i.code)}/revoke`, { method: 'POST' });
                            return `Revoked invite ${i.code}`;
                          })
                        }
                      >
                        Revoke
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {tab === 'users' && (
        <section style={cardStyle}>
          <h2 style={{ marginTop: 0 }}>Users &amp; Verification Decisions</h2>
          <div style={{ display: 'flex', gap: 10, marginBottom: 12, flexWrap: 'wrap' }}>
            <input value={userSearch} onChange={(e) => setUserSearch(e.target.value)} placeholder="Filter by name or email..." style={inputStyle} />
            <input value={adminActionReason} onChange={(e) => setAdminActionReason(e.target.value)} placeholder="Mandatory audit reason for decisions..." style={{ ...inputStyle, flex: 1 }} />
          </div>
          <table style={tableStyle}>
            <thead>
              <tr>
                <th style={thStyle}>Student</th>
                <th style={thStyle}>College</th>
                <th style={thStyle}>Verification</th>
                <th style={thStyle}>Balance (Sim)</th>
                <th style={thStyle}>Status</th>
                <th style={thStyle}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {users
                .filter((u) => !userSearch.trim() || `${u.displayName} ${u.email}`.toLowerCase().includes(userSearch.toLowerCase()))
                .map((u) => (
                  <tr key={u.id}>
                    <td style={tdStyle}><strong>{u.displayName}</strong><br /><span style={{ fontSize: 12, color: '#64748B' }}>{u.email} ({u.role})</span></td>
                    <td style={tdStyle}>{u.collegeName}</td>
                    <td style={tdStyle}>{u.verificationStatus}</td>
                    <td style={tdStyle}>{inr(u.simulatedBalancePaise)}</td>
                    <td style={tdStyle}>{u.isActive ? (u.marketplaceRestricted ? 'RESTRICTED' : 'ACTIVE') : 'DISABLED'}</td>
                    <td style={{ ...tdStyle, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      <button
                        style={btnPrimary}
                        onClick={() =>
                          runAction(async () => {
                            await apiCall(`/admin/verifications/${u.id}/decision`, {
                              method: 'POST',
                              body: JSON.stringify({ status: 'VERIFIED', reason: adminActionReason || 'Admin approved' }),
                            });
                            return `Verified ${u.displayName}`;
                          })
                        }
                      >
                        Verify
                      </button>
                      <button
                        style={btnSecondary}
                        onClick={() =>
                          runAction(async () => {
                            if (adminActionReason.trim().length < 3) throw new Error('Enter an audit reason above first');
                            await apiCall(`/admin/verifications/${u.id}/decision`, {
                              method: 'POST',
                              body: JSON.stringify({ status: 'REJECTED', reason: adminActionReason }),
                            });
                            return `Rejected verification for ${u.displayName}`;
                          })
                        }
                      >
                        Reject
                      </button>
                      <button
                        style={btnDanger}
                        onClick={() =>
                          runAction(async () => {
                            if (adminActionReason.trim().length < 3) throw new Error('Enter an audit reason above first');
                            await apiCall(`/admin/users/${u.id}/status`, {
                              method: 'POST',
                              body: JSON.stringify({ isActive: !u.isActive, reason: adminActionReason }),
                            });
                            return `${u.isActive ? 'Disabled' : 'Re-enabled'} ${u.displayName}`;
                          })
                        }
                      >
                        {u.isActive ? 'Disable' : 'Enable'}
                      </button>
                    </td>
                  </tr>
                ))}
            </tbody>
          </table>
        </section>
      )}

      {tab === 'catalog' && (
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
          <section style={cardStyle}>
            <h2 style={{ marginTop: 0 }}>Fictional Colleges</h2>
            <div style={{ display: 'grid', gap: 8, marginBottom: 12 }}>
              <input value={newCollegeName} onChange={(e) => setNewCollegeName(e.target.value)} placeholder="College Name (Demo)" style={inputStyle} />
              <input value={newCollegeShort} onChange={(e) => setNewCollegeShort(e.target.value)} placeholder="Short Code" style={inputStyle} />
              <div style={{ display: 'flex', gap: 8 }}>
                <input value={newCollegeCity} onChange={(e) => setNewCollegeCity(e.target.value)} placeholder="City" style={{ ...inputStyle, flex: 1 }} />
                <input value={newCollegeState} onChange={(e) => setNewCollegeState(e.target.value)} placeholder="State" style={{ ...inputStyle, flex: 1 }} />
              </div>
              <button
                style={btnPrimary}
                onClick={() =>
                  runAction(async () => {
                    await apiCall('/admin/colleges', {
                      method: 'POST',
                      body: JSON.stringify({ name: newCollegeName, shortName: newCollegeShort, city: newCollegeCity, state: newCollegeState }),
                    });
                    setNewCollegeName('');
                    setNewCollegeShort('');
                    return 'Added fictional college.';
                  })
                }
              >
                Add College
              </button>
            </div>
            {colleges.map((c) => (
              <div key={c.id} style={{ padding: '8px 0', borderTop: '1px solid #E2E8F0', display: 'flex', justifyContent: 'space-between' }}>
                <div><strong>{c.name}</strong> ({c.shortName}) — {c.city}</div>
                <button
                  style={btnSecondary}
                  onClick={() =>
                    runAction(async () => {
                      await apiCall(`/admin/colleges/${c.id}`, { method: 'PATCH', body: JSON.stringify({ isActive: !c.isActive }) });
                      return `Updated ${c.shortName}`;
                    })
                  }
                >
                  {c.isActive ? 'Active' : 'Inactive'}
                </button>
              </div>
            ))}
          </section>

          <section style={cardStyle}>
            <h2 style={{ marginTop: 0 }}>Approved Service Categories</h2>
            <div style={{ display: 'grid', gap: 8, marginBottom: 12 }}>
              <input value={newCatSlug} onChange={(e) => setNewCatSlug(e.target.value)} placeholder="slug (e.g., audio-editing)" style={inputStyle} />
              <input value={newCatName} onChange={(e) => setNewCatName(e.target.value)} placeholder="Category Name" style={inputStyle} />
              <input value={newCatDesc} onChange={(e) => setNewCatDesc(e.target.value)} placeholder="Description" style={inputStyle} />
              <button
                style={btnPrimary}
                onClick={() =>
                  runAction(async () => {
                    await apiCall('/admin/categories', {
                      method: 'POST',
                      body: JSON.stringify({ slug: newCatSlug, name: newCatName, description: newCatDesc, supportsRemote: true }),
                    });
                    setNewCatSlug('');
                    setNewCatName('');
                    setNewCatDesc('');
                    return 'Added category.';
                  })
                }
              >
                Add Category
              </button>
            </div>
            {categories.map((c) => (
              <div key={c.id} style={{ padding: '8px 0', borderTop: '1px solid #E2E8F0', display: 'flex', justifyContent: 'space-between' }}>
                <div><strong>{c.name}</strong> ({c.supportsRemote ? 'Remote OK' : 'Campus Synthetic'})</div>
                <button
                  style={btnSecondary}
                  onClick={() =>
                    runAction(async () => {
                      await apiCall(`/admin/categories/${c.id}`, { method: 'PATCH', body: JSON.stringify({ isActive: !c.isActive }) });
                      return `Updated ${c.name}`;
                    })
                  }
                >
                  {c.isActive ? 'Active' : 'Inactive'}
                </button>
              </div>
            ))}
          </section>
        </div>
      )}

      {tab === 'marketplace' && (
        <div style={{ display: 'grid', gap: 16 }}>
          <section style={cardStyle}>
            <h2 style={{ marginTop: 0 }}>Service Requests</h2>
            <table style={tableStyle}>
              <thead>
                <tr>
                  <th style={thStyle}>Title</th>
                  <th style={thStyle}>Requester</th>
                  <th style={thStyle}>Price</th>
                  <th style={thStyle}>Status</th>
                  <th style={thStyle}>Price History</th>
                </tr>
              </thead>
              <tbody>
                {tasks.map((t) => (
                  <tr key={t.id}>
                    <td style={tdStyle}><strong>{t.title}</strong> ({t.categoryName})</td>
                    <td style={tdStyle}>{t.requesterName}</td>
                    <td style={tdStyle}>{inr(t.currentPricePaise)} (v{t.priceVersion})</td>
                    <td style={tdStyle}>{t.status}</td>
                    <td style={tdStyle}>
                      <button
                        style={btnSecondary}
                        onClick={async () => {
                          const ph = await apiCall(`/tasks/${t.id}/price-history`);
                          setSelectedTaskPriceHistory({ taskId: t.id, items: ph.items || [] });
                        }}
                      >
                        Inspect History
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {selectedTaskPriceHistory && (
              <div style={{ marginTop: 10, padding: 10, background: '#F8FAFC', borderRadius: 8 }}>
                <strong>Price History ({selectedTaskPriceHistory.taskId}):</strong>{' '}
                {selectedTaskPriceHistory.items.length === 0
                  ? 'No price increases recorded.'
                  : selectedTaskPriceHistory.items.map((p) => `v${p.revisionNumber}: ${inr(p.previousPricePaise)}→${inr(p.newPricePaise)}`).join(', ')}
              </div>
            )}
          </section>

          <section style={cardStyle}>
            <h2 style={{ marginTop: 0 }}>Orders &amp; Per-Order Reconciliation</h2>
            <table style={tableStyle}>
              <thead>
                <tr>
                  <th style={thStyle}>Service</th>
                  <th style={thStyle}>Parties</th>
                  <th style={thStyle}>Price / Dep</th>
                  <th style={thStyle}>Status</th>
                  <th style={thStyle}>Reconciliation</th>
                </tr>
              </thead>
              <tbody>
                {orders.map((o) => (
                  <tr key={o.id}>
                    <td style={tdStyle}><strong>{o.serviceTitle}</strong></td>
                    <td style={tdStyle}>{o.requesterName} → {o.providerName}</td>
                    <td style={tdStyle}>{inr(o.acceptedPricePaise)} / {inr(o.depositAmountPaise)}</td>
                    <td style={tdStyle}>{o.status} ({o.settlementOutcome || o.paymentStatus})</td>
                    <td style={tdStyle}>
                      <button
                        style={btnSecondary}
                        onClick={async () => {
                          const r = await apiCall(`/admin/orders/${o.id}/reconciliation`);
                          setSelectedOrderRecon(r);
                        }}
                      >
                        Verify Ledger
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {selectedOrderRecon && (
              <pre style={{ marginTop: 12, padding: 12, background: '#0F172A', color: '#E2E8F0', borderRadius: 8, fontSize: 12, overflow: 'auto' }}>
                {JSON.stringify(selectedOrderRecon, null, 2)}
              </pre>
            )}
          </section>
        </div>
      )}

      {tab === 'disputes' && (
        <section style={cardStyle}>
          <h2 style={{ marginTop: 0 }}>Dispute Inspection &amp; Resolution</h2>
          <table style={{ ...tableStyle, marginBottom: 16 }}>
            <thead>
              <tr>
                <th style={thStyle}>Service / Order</th>
                <th style={thStyle}>Opened By</th>
                <th style={thStyle}>Reason</th>
                <th style={thStyle}>Status</th>
                <th style={thStyle}>Select</th>
              </tr>
            </thead>
            <tbody>
              {disputes.map((d) => (
                <tr key={d.id}>
                  <td style={tdStyle}><strong>{d.serviceTitle}</strong><br /><span style={{ fontSize: 12 }}>{d.requesterName} vs {d.providerName}</span></td>
                  <td style={tdStyle}>{d.openedByName}</td>
                  <td style={tdStyle}>{d.reason}</td>
                  <td style={tdStyle}>{d.status}</td>
                  <td style={tdStyle}>
                    <button style={btnPrimary} onClick={() => setDisputeId(d.id)}>Select</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <input value={disputeId} onChange={(e) => setDisputeId(e.target.value)} placeholder="Dispute UUID (select above)" style={{ ...inputStyle, width: 280 }} />
            <select value={disputeOutcome} onChange={(e) => setDisputeOutcome(e.target.value)} style={inputStyle}>
              <option value="RESOLVED_PROVIDER_DEFAULT">RESOLVED_PROVIDER_DEFAULT</option>
              <option value="RESOLVED_SUCCESS">RESOLVED_SUCCESS</option>
              <option value="RESOLVED_NO_FAULT">RESOLVED_NO_FAULT</option>
            </select>
            <input value={disputeReason} onChange={(e) => setDisputeReason(e.target.value)} placeholder="Mandatory audit resolution reason (min 5 chars)" style={{ ...inputStyle, flex: 1 }} />
            <button
              style={btnDanger}
              onClick={() =>
                runAction(async () => {
                  const res = await apiCall(`/admin/disputes/${disputeId}/resolve`, {
                    method: 'POST',
                    body: JSON.stringify({
                      outcome: disputeOutcome,
                      resolutionReason: disputeReason,
                      idempotencyKey: `admin-disp-${disputeId}`,
                    }),
                  });
                  setDisputeReason('');
                  return `Dispute resolved: ${res.status}`;
                })
              }
            >
              Resolve Dispute
            </button>
          </div>
        </section>
      )}

      {tab === 'moderation' && (
        <div style={{ display: 'grid', gap: 16 }}>
          <section style={cardStyle}>
            <h2 style={{ marginTop: 0 }}>Abuse &amp; Safety Reports</h2>
            {reports.length === 0 ? <p>No reports filed.</p> : reports.map((r) => (
              <div key={r.id} style={{ padding: '8px 0', borderTop: '1px solid #E2E8F0', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <div>
                  <strong>[{r.status}] {r.targetType}</strong> reported by {r.reporterName}: {r.reason}
                </div>
                {r.status === 'OPEN' && (
                  <div style={{ display: 'flex', gap: 6 }}>
                    <button
                      style={btnPrimary}
                      onClick={() =>
                        runAction(async () => {
                          await apiCall(`/admin/reports/${r.id}/resolve`, {
                            method: 'POST',
                            body: JSON.stringify({ status: 'REVIEWED', adminNotes: 'Reviewed and actioned by admin' }),
                          });
                          return `Marked report ${r.id} REVIEWED`;
                        })
                      }
                    >
                      Mark Reviewed
                    </button>
                    <button
                      style={btnSecondary}
                      onClick={() =>
                        runAction(async () => {
                          await apiCall(`/admin/reports/${r.id}/resolve`, {
                            method: 'POST',
                            body: JSON.stringify({ status: 'DISMISSED', adminNotes: 'Dismissed after review' }),
                          });
                          return `Dismissed report ${r.id}`;
                        })
                      }
                    >
                      Dismiss
                    </button>
                  </div>
                )}
              </div>
            ))}
          </section>

          <section style={cardStyle}>
            <h2 style={{ marginTop: 0 }}>Review Moderation</h2>
            {reviews.length === 0 ? <p>No reviews yet.</p> : reviews.map((rv) => (
              <div key={rv.id} style={{ padding: '8px 0', borderTop: '1px solid #E2E8F0', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <div>
                  <strong>{rv.rating}★</strong> {rv.reviewerName} → {rv.reviewedName} ({rv.categoryName}) [{rv.moderationStatus}]: {rv.comment || 'No comment'}
                </div>
                <div style={{ display: 'flex', gap: 6 }}>
                  {(['PUBLISHED', 'FLAGGED', 'HIDDEN'] as const).map((st) => (
                    <button
                      key={st}
                      style={rv.moderationStatus === st ? btnPrimary : btnSecondary}
                      onClick={() =>
                        runAction(async () => {
                          await apiCall(`/admin/reviews/${rv.id}/moderate`, {
                            method: 'POST',
                            body: JSON.stringify({ moderationStatus: st, reason: `Admin moderation set ${st}` }),
                          });
                          return `Review ${rv.id} -> ${st}`;
                        })
                      }
                    >
                      {st}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </section>

          <section style={cardStyle}>
            <h2 style={{ marginTop: 0 }}>Recent Audit Logs</h2>
            {auditLogs.map((a) => (
              <div key={a.id} style={{ fontSize: 12, padding: '4px 0', borderTop: '1px solid #F1F5F9' }}>
                <strong>{a.action}</strong> ({a.entityType}:{a.entityId}) • {new Date(a.createdAt).toLocaleString()}
              </div>
            ))}
          </section>
        </div>
      )}
    </main>
  );
}

const cardStyle: React.CSSProperties = {
  background: '#fff',
  border: '1px solid #E2E8F0',
  borderRadius: 10,
  padding: 16,
};

const inputStyle: React.CSSProperties = {
  padding: 8,
  borderRadius: 6,
  border: '1px solid #CBD5E1',
};

const btnPrimary: React.CSSProperties = {
  background: '#4F46E5',
  color: '#fff',
  border: 0,
  padding: '8px 12px',
  borderRadius: 6,
  fontWeight: 600,
  cursor: 'pointer',
};

const btnSecondary: React.CSSProperties = {
  background: '#F1F5F9',
  color: '#0F172A',
  border: '1px solid #CBD5E1',
  padding: '8px 12px',
  borderRadius: 6,
  fontWeight: 600,
  cursor: 'pointer',
};

const btnDanger: React.CSSProperties = {
  background: '#DC2626',
  color: '#fff',
  border: 0,
  padding: '8px 12px',
  borderRadius: 6,
  fontWeight: 600,
  cursor: 'pointer',
};

const tableStyle: React.CSSProperties = {
  width: '100%',
  borderCollapse: 'collapse',
  fontSize: 13,
};

const thStyle: React.CSSProperties = {
  textAlign: 'left',
  borderBottom: '1px solid #CBD5E1',
  padding: '8px 6px',
  color: '#475569',
};

const tdStyle: React.CSSProperties = {
  borderBottom: '1px solid #F1F5F9',
  padding: '8px 6px',
  verticalAlign: 'top',
};
