import React from 'react';

export const metadata = {
  title: 'CampusConnect Admin',
  description: 'Administration, verification, ledger reconciliation, and dispute resolution console.',
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body style={{ margin: 0, backgroundColor: '#F8FAFC', color: '#0F172A' }}>{children}</body>
    </html>
  );
}
