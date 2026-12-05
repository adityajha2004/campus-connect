import React from 'react';
import './globals.css';

export const metadata = {
  title: 'CampusConnect Admin',
  description: 'Administration, verification, ledger reconciliation, and dispute resolution console.',
  robots: { index: false, follow: false },
};

const themeScript = `try{var t=localStorage.getItem('cc_admin_theme');if(t)document.documentElement.dataset.theme=t}catch(e){}`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
