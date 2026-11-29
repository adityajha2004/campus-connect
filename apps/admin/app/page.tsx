'use client';
import React, { useEffect, useState } from 'react';

const API = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:4000/api/v1';

export default function AdminDashboardPage() {
  const [token, setToken] = useState('');
  const [email, setEmail] = useState('admin@campusconnect.demo');
  const [password, setPassword] = useState('AdminDemo123!');
  const [metrics, setMetrics] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);

  const loginAdmin = async () => {
    setError(null);
    const res = await fetch(`${API}/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
    });
    const data = await res.json();
    if (!res.ok) return setError(data.detail || 'Login failed');
    setToken(data.token);
  };

  useEffect(() => {
    if (!token) return;
    fetch(`${API}/admin/metrics`, { headers: { Authorization: `Bearer ${token}` } })
      .then((r) => r.json())
      .then(setMetrics)
      .catch((e) => setError(e.message));
  }, [token]);

  return (
    <main style={{ fontFamily: 'system-ui, sans-serif', maxWidth: 960, margin: '40px auto', padding: 20 }}>
      <h1 style={{ color: '#4F46E5' }}>CampusConnect Admin Console</h1>
      <p style={{ color: '#475569' }}>Database-derived marketplace metrics, ledger reconciliation &amp; dispute resolution.</p>

      {!token ? (
        <div style={{ display: 'flex', gap: 8, marginTop: 20 }}>
          <input value={email} onChange={(e) => setEmail(e.target.value)} placeholder="Admin Email" style={{ padding: 8 }} />
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Password" style={{ padding: 8 }} />
          <button onClick={loginAdmin} style={{ background: '#4F46E5', color: '#fff', border: 0, padding: '8px 16px', borderRadius: 6 }}>
            Sign In
          </button>
        </div>
      ) : metrics ? (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 16, marginTop: 24 }}>
          {[
            ['Registered Students', metrics.totalRegisteredUsers],
            ['Verified Students', metrics.verifiedUsers],
            ['Active Open Requests', metrics.activeServiceRequests],
            ['Completed Services', metrics.completedServices],
            ['Confirmed Defaults', metrics.confirmedDefaults],
            ['Unresolved Disputes', metrics.unresolvedDisputes],
            ['Provider Earnings (Simulated)', `₹${(metrics.simulatedProviderEarningsPaise / 100).toFixed(2)}`],
            ['Default Allocations (Simulated)', `₹${(metrics.simulatedDefaultAllocationsPaise / 100).toFixed(2)}`],
            ['Ledger Balanced', metrics.ledgerReconciliation?.balanced ? 'YES (Debits == Credits)' : 'MISMATCH'],
          ].map(([label, val]) => (
            <div key={String(label)} style={{ border: '1px solid #E2E8F0', borderRadius: 10, padding: 16 }}>
              <div style={{ fontSize: 12, color: '#64748B' }}>{label}</div>
              <div style={{ fontSize: 22, fontWeight: 700, marginTop: 6 }}>{String(val)}</div>
            </div>
          ))}
        </div>
      ) : (
        <p>Loading metrics...</p>
      )}
      {error && <p style={{ color: '#DC2626' }}>{error}</p>}
    </main>
  );
}
