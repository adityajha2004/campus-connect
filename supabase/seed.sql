-- ============================================================================
-- CampusConnect Synthetic Seed Data
-- 3 Fictional Colleges + Synthetic Campus Zones + 14 Approved Categories
-- + Financial Policy v1 (10% provider deposit, 50% requester compensation, 0% fee)
-- ============================================================================

INSERT INTO financial_policy_versions (
  version, provider_deposit_bps, requester_compensation_bps, success_commission_bps, rounding_rule, is_active
) VALUES (
  'v1', 1000, 5000, 0, 'HALF_UP_INTEGER_PAISE', TRUE
) ON CONFLICT (version) DO NOTHING;

-- 3 Fictional Demonstration Colleges
INSERT INTO colleges (id, name, short_name, city, state, is_active, synthetic_zones) VALUES
  (
    '11111111-1111-4111-8111-111111111101',
    'Northbridge Institute of Technology (Demo)',
    'NIT-Demo',
    'New Delhi',
    'Delhi',
    TRUE,
    '[{"code":"NB-LIB","name":"Central Library Zone","lat":28.6139,"lng":77.2090},{"code":"NB-ENG","name":"Engineering Block Zone","lat":28.6165,"lng":77.2115},{"code":"NB-HST","name":"North Hostel Zone","lat":28.6190,"lng":77.2060}]'::jsonb
  ),
  (
    '11111111-1111-4111-8111-111111111102',
    'Riverview School of Design & Computing (Demo)',
    'RSDC-Demo',
    'New Delhi',
    'Delhi',
    TRUE,
    '[{"code":"RV-DES","name":"Design Studio Zone","lat":28.6310,"lng":77.2210},{"code":"RV-HUB","name":"Student Hub Zone","lat":28.6335,"lng":77.2245}]'::jsonb
  ),
  (
    '11111111-1111-4111-8111-111111111103',
    'Crestwood College of Sciences & Arts (Demo)',
    'CCSA-Demo',
    'Bengaluru',
    'Karnataka',
    TRUE,
    '[{"code":"CW-SCI","name":"Science Quad Zone","lat":12.9716,"lng":77.5946},{"code":"CW-AUD","name":"Auditorium Plaza Zone","lat":12.9742,"lng":77.5975}]'::jsonb
  )
ON CONFLICT (id) DO NOTHING;

INSERT INTO college_domains (college_id, domain) VALUES
  ('11111111-1111-4111-8111-111111111101', 'nit-demo.edu.in'),
  ('11111111-1111-4111-8111-111111111102', 'rsdc-demo.edu.in'),
  ('11111111-1111-4111-8111-111111111103', 'ccsa-demo.edu.in')
ON CONFLICT (domain) DO NOTHING;

-- 14 Approved Service Categories (category-independent engine)
INSERT INTO categories (id, slug, name, description, supports_remote) VALUES
  ('22222222-2222-4222-8222-222222222201', 'academic-tutoring', 'Academic Tutoring', '1-on-1 concept explanations and exam-prep coaching (no exam impersonation).', TRUE),
  ('22222222-2222-4222-8222-222222222202', 'doubt-solving', 'Doubt Solving', 'Quick live walkthroughs for tricky coursework concepts and problem-solving methods.', TRUE),
  ('22222222-2222-4222-8222-222222222203', 'study-material-assistance', 'Study-Material Assistance', 'Organizing lecture notes, flashcards, and revision guides from your own materials.', TRUE),
  ('22222222-2222-4222-8222-222222222204', 'programming-mentorship', 'Programming Mentorship', 'Guided coding mentorship, architecture reviews, and DSA practice.', TRUE),
  ('22222222-2222-4222-8222-222222222205', 'debugging-assistance', 'Debugging Assistance', 'Pair-debugging build errors, runtime bugs, and environment issues.', TRUE),
  ('22222222-2222-4222-8222-222222222206', 'graphic-design', 'Graphic Design', 'Club posters, social graphics, logos, and visual layouts.', TRUE),
  ('22222222-2222-4222-8222-222222222207', 'video-editing', 'Video Editing', 'Event reels, project demos, captions, and clean video cuts.', TRUE),
  ('22222222-2222-4222-8222-222222222208', 'presentation-design', 'Presentation Design', 'Pitch decks, seminar slides, and visual storytelling polish.', TRUE),
  ('22222222-2222-4222-8222-222222222209', 'college-event-volunteering', 'College Event Volunteering', 'Authorized on-campus fest, hackathon, or club event volunteer support.', FALSE),
  ('22222222-2222-4222-8222-222222222210', 'event-organization-assistance', 'Event Organization Assistance', 'Scheduling, logistics planning, and registration desk coordination.', TRUE),
  ('22222222-2222-4222-8222-222222222211', 'photography', 'Photography', 'Campus events, club headshots, and portfolio photo sessions.', FALSE),
  ('22222222-2222-4222-8222-222222222212', 'technical-assistance', 'Technical Assistance', 'Laptop setup, Linux dual-boot help, Git/IDE troubleshooting, and AV setup.', TRUE),
  ('22222222-2222-4222-8222-222222222213', 'career-mentorship', 'Career Mentorship', 'Resume reviews, mock interviews, and internship preparation.', TRUE),
  ('22222222-2222-4222-8222-222222222214', 'other-approved-services', 'Other Approved Student Services', 'Other policy-compliant peer assistance approved by platform moderators.', TRUE)
ON CONFLICT (id) DO NOTHING;

-- Sample configurable category fields
INSERT INTO category_fields (category_id, field_key, label, field_type, is_required, options) VALUES
  ('22222222-2222-4222-8222-222222222201', 'subject', 'Subject / Course', 'TEXT', TRUE, '[]'::jsonb),
  ('22222222-2222-4222-8222-222222222201', 'level', 'Difficulty Level', 'SELECT', FALSE, '["Introductory","Intermediate","Advanced"]'::jsonb),
  ('22222222-2222-4222-8222-222222222204', 'language', 'Programming Language', 'TEXT', TRUE, '[]'::jsonb),
  ('22222222-2222-4222-8222-222222222206', 'deliverable_format', 'Deliverable Format', 'SELECT', FALSE, '["PNG","SVG","Figma","PDF"]'::jsonb)
ON CONFLICT (category_id, field_key) DO NOTHING;

-- Platform simulated ledger accounts
INSERT INTO simulated_accounts (account_code, account_type, is_simulated) VALUES
  ('PLATFORM:DEMO_FAUCET', 'DEMO_FAUCET', TRUE),
  ('PLATFORM:SUCCESS_FEE', 'PLATFORM_SUCCESS_FEE', TRUE),
  ('PLATFORM:DEFAULT_ALLOCATION', 'PLATFORM_DEFAULT_ALLOCATION', TRUE)
ON CONFLICT (account_code) DO NOTHING;

INSERT INTO simulated_account_balances (account_id, balance_paise)
SELECT id, 0 FROM simulated_accounts
ON CONFLICT (account_id) DO NOTHING;
