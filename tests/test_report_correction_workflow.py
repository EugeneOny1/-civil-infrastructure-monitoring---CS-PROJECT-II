"""
Targeted Regression Tests for Citizen–Administrator Post-Submission Report Corrections:
- Citizen request validation, strict allowlist, MongoDB operator rejection, ownership guard
- Evidence preservation (photos, AI classes, confidence, bboxes, RVSI, FHWA, notebook, lifecycle)
- Administrator exclusive approval/rejection, mandatory rejection reason, KPI counts, concurrency/repeat 409
- Geographic integrity protection (Verified/Under Review >25m & Resolved coordinate lock, stale-state guard)
- Metadata & coordinate synchronization across My Reports and Infrastructure Map
- Citizen notifications (submitted, approved, rejected with explanation)
- Frontend HTML/JS/CSS & modal diff/mini-map conditional rendering verification
"""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from backend.app import create_app
from backend.app.services.database import db_service
from backend.app.utils.auth_helpers import create_access_token

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestReportCorrectionWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app('testing')
        cls.app.config['TESTING'] = True
        cls.client = cls.app.test_client()

    def _make_token(self, user_dict):
        with self.app.app_context():
            return create_access_token(user_dict)

    def _auth_headers(self, token):
        return {'Authorization': f'Bearer {token}'}

    def _cleanup_isolated_records(self):
        test_emails = {
            'corr.admin@infravision.test',
            'corr.citizen1@infravision.test',
            'corr.citizen2@infravision.test',
            'corr.engineer@infravision.test',
        }
        user_ids = set(getattr(self, 'created_user_ids', []))
        for u in db_service.find('users', {}):
            if str(u.get('email') or '').lower() in test_emails:
                uid = str(u.get('_id') or u.get('user_id') or '')
                if uid:
                    user_ids.add(uid)

        report_ids = set(getattr(self, 'created_report_ids', []))
        for r in db_service.find('infrastructure_reports', {}):
            if str(r.get('user_id') or '') in user_ids:
                rid = str(r.get('_id') or r.get('report_id') or '')
                if rid:
                    report_ids.add(rid)

        for rid in report_ids:
            db_service.delete_one('infrastructure_reports', {'_id': rid})
            for col in (
                'submitted_images',
                'ai_assessments',
                'report_correction_requests',
                'citizen_notifications',
            ):
                db_service.delete_many(col, {'report_id': rid})

        for uid in user_ids:
            db_service.delete_one('users', {'_id': uid})
            db_service.delete_many('citizen_notifications', {'user_id': uid})
            db_service.delete_many('report_correction_requests', {'requested_by_id': uid})

    def setUp(self):
        self.created_user_ids = []
        self.created_report_ids = []
        self._cleanup_isolated_records()

        self.admin_id = str(db_service.insert('users', {
            'name': 'Correction Admin',
            'email': 'corr.admin@infravision.test',
            'password_hash': 'hashed',
            'role': 'admin',
            'verification_status': 'verified',
            'two_factor_enabled': True,
        }))
        self.citizen1_id = str(db_service.insert('users', {
            'name': 'Citizen Owner',
            'email': 'corr.citizen1@infravision.test',
            'password_hash': 'hashed',
            'role': 'citizen',
            'verification_status': 'verified',
            'two_factor_enabled': False,
        }))
        self.citizen2_id = str(db_service.insert('users', {
            'name': 'Other Citizen',
            'email': 'corr.citizen2@infravision.test',
            'password_hash': 'hashed',
            'role': 'citizen',
            'verification_status': 'verified',
            'two_factor_enabled': False,
        }))
        self.engineer_id = str(db_service.insert('users', {
            'name': 'Verified Engineer',
            'email': 'corr.engineer@infravision.test',
            'password_hash': 'hashed',
            'role': 'engineer',
            'engineering_category': 'Professional Engineer',
            'professional_reg_no': 'A97701',
            'verification_status': 'verified',
            'two_factor_enabled': True,
        }))
        self.created_user_ids.extend([self.admin_id, self.citizen1_id, self.citizen2_id, self.engineer_id])

        self.admin_token = self._make_token({
            'user_id': self.admin_id,
            'email': 'corr.admin@infravision.test',
            'role': 'admin',
            'name': 'Correction Admin',
            'verification_status': 'verified',
        })
        self.citizen1_token = self._make_token({
            'user_id': self.citizen1_id,
            'email': 'corr.citizen1@infravision.test',
            'role': 'citizen',
            'name': 'Citizen Owner',
            'verification_status': 'verified',
        })
        self.citizen2_token = self._make_token({
            'user_id': self.citizen2_id,
            'email': 'corr.citizen2@infravision.test',
            'role': 'citizen',
            'name': 'Other Citizen',
            'verification_status': 'verified',
        })
        self.engineer_token = self._make_token({
            'user_id': self.engineer_id,
            'email': 'corr.engineer@infravision.test',
            'role': 'engineer',
            'name': 'Verified Engineer',
            'verification_status': 'verified',
        })

    def tearDown(self):
        self._cleanup_isolated_records()

    def _seed_report(self, status='Received', lat=-1.2921, lng=36.8219):
        rep_id = str(db_service.insert('infrastructure_reports', {
            'user_id': self.citizen1_id,
            'status': status,
            'description': 'Original pothole description on outer lane.',
            'latitude': lat,
            'longitude': lng,
            'date_submitted': '2026-11-28T10:00:00Z',
            'metadata': {
                'display_id': 'REP-2026-COR1',
                'location_name': 'Ngong Road KM 2',
                'landmark': 'Near bus stop',
                'asset_type': 'Road / Pavement',
                'defect_class': 'Pothole',
                'relative_severity': 'Critical',
                'report_rvsi': 78.4,
                'rvsi_score': 78.4,
                'confidence_score': 0.89,
                'latitude': lat,
                'longitude': lng,
                'physical_engineering_assessment': {'physical_severity': 'High', 'standard': 'FHWA_Pothole'},
                'inspection_notebook': {'checklist': [{'id': 1, 'done': True}], 'notes': 'Initial field note'},
            },
        }))
        self.created_report_ids.append(rep_id)

        img_id = str(db_service.insert('submitted_images', {
            'report_id': rep_id,
            'image_path': 'seed_pothole.jpg',
            'original_filename': 'pothole_orig.jpg',
            'file_size': 12345,
        }))
        db_service.insert('ai_assessments', {
            'report_id': rep_id,
            'image_id': img_id,
            'defect_class': 'Pothole',
            'confidence_score': 0.89,
            'bounding_box': [0.1, 0.1, 0.6, 0.7],
            'rvsi_score': 78.4,
            'relative_severity': 'Critical',
        })
        return rep_id

    def test_01_citizen_correction_submission_validation_and_immutability(self):
        rep_id = self._seed_report(status='Received')

        # 1) Non-owner citizen forbidden (403)
        r_other = self.client.post(
            f'/api/reports/{rep_id}/correction-requests',
            headers=self._auth_headers(self.citizen2_token),
            json={'location_name': 'Ngong Road KM 3', 'reason': 'Wrong kilometer marker'},
        )
        self.assertEqual(r_other.status_code, 403)

        # 2) Protected fields rejected (400)
        for bad_payload in [
            {'defect_class': 'Crack', 'reason': 'Trying to alter AI class'},
            {'rvsi_score': 10.0, 'reason': 'Trying to alter RVSI'},
            {'status': 'Resolved', 'reason': 'Trying to bypass lifecycle'},
            {'image_path': 'other.jpg', 'reason': 'Trying to swap photo'},
            {'$set': {'status': 'Resolved'}, 'reason': 'MongoDB operator injection'},
        ]:
            r_bad = self.client.post(
                f'/api/reports/{rep_id}/correction-requests',
                headers=self._auth_headers(self.citizen1_token),
                json=bad_payload,
            )
            self.assertEqual(r_bad.status_code, 400, f"Expected 400 for {bad_payload}")

        # 3) Unchanged values rejected (400)
        r_noop = self.client.post(
            f'/api/reports/{rep_id}/correction-requests',
            headers=self._auth_headers(self.citizen1_token),
            json={'location_name': 'Ngong Road KM 2', 'reason': 'Nothing actually changed'},
        )
        self.assertEqual(r_noop.status_code, 400)

        # 4) Valid correction request submitted (201)
        r_ok = self.client.post(
            f'/api/reports/{rep_id}/correction-requests',
            headers=self._auth_headers(self.citizen1_token),
            json={
                'location_name': 'Ngong Road KM 2.5 near Adams Arcade',
                'description': 'Deep pothole in southbound inner lane.',
                'reason': 'Pinned kilometer marker was slightly off and added lane detail.',
            },
        )
        self.assertEqual(r_ok.status_code, 201, r_ok.get_data(as_text=True))
        req_doc = r_ok.get_json()['correction_request']
        self.assertEqual(req_doc['status'], 'Pending')
        self.assertEqual(set(req_doc['changed_fields']), {'location_name', 'description'})

        # 5) Original report remains UNCHANGED while Pending
        live = db_service.find_one('infrastructure_reports', {'_id': rep_id})
        self.assertEqual(live['metadata']['location_name'], 'Ngong Road KM 2')
        self.assertEqual(live['description'], 'Original pothole description on outer lane.')

        # 6) Duplicate simultaneous Pending request prevented (409)
        r_dup = self.client.post(
            f'/api/reports/{rep_id}/correction-requests',
            headers=self._auth_headers(self.citizen1_token),
            json={'landmark': 'Opposite petrol station', 'reason': 'Second simultaneous request'},
        )
        self.assertEqual(r_dup.status_code, 409)

        # 7) Citizen & Admin notifications created; My Reports exposes Pending status
        cit_notifs = self.client.get('/api/users/notifications', headers=self._auth_headers(self.citizen1_token)).get_json()['notifications']
        self.assertTrue(any(n.get('event_type') == 'correction_submitted' and n.get('report_id') == rep_id for n in cit_notifs))
        adm_notifs = self.client.get('/api/users/notifications', headers=self._auth_headers(self.admin_token)).get_json()['notifications']
        self.assertTrue(any(n.get('event_type') == 'correction_requested' and n.get('report_id') == rep_id for n in adm_notifs))

        my_reps = self.client.get('/api/users/reports', headers=self._auth_headers(self.citizen1_token)).get_json()['reports']
        matched = [m for m in my_reps if str(m['report'].get('_id')) == rep_id]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]['latest_correction_request']['status'], 'Pending')

    def test_02_admin_kpi_approval_sync_evidence_preservation_and_concurrency(self):
        rep_id = self._seed_report(status='Received', lat=-1.2921, lng=36.8219)

        # Baseline pending count before request
        dash_before = self.client.get('/api/admin/dashboard', headers=self._auth_headers(self.admin_token)).get_json()
        base_pending = dash_before['overview']['pending_corrections_count']

        r_sub = self.client.post(
            f'/api/reports/{rep_id}/correction-requests',
            headers=self._auth_headers(self.citizen1_token),
            json={
                'location_name': 'Ngong Road Junction Mall Entry',
                'latitude': -1.2995,
                'longitude': 36.7625,
                'reason': 'GPS defaulted to downtown; actual pothole is at Junction Mall.',
            },
        )
        self.assertEqual(r_sub.status_code, 201)
        req_id = r_sub.get_json()['correction_request']['request_id']

        # KPI incremented by 1
        dash_during = self.client.get('/api/admin/dashboard', headers=self._auth_headers(self.admin_token)).get_json()
        self.assertEqual(dash_during['overview']['pending_corrections_count'], base_pending + 1)

        # Unauthorized roles (Citizen & Engineer) blocked (403)
        for tok in (self.citizen1_token, self.engineer_token):
            self.assertEqual(
                self.client.get('/api/admin/correction-requests', headers=self._auth_headers(tok)).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    f'/api/admin/correction-requests/{req_id}/decision',
                    headers=self._auth_headers(tok),
                    json={'decision': 'approve'},
                ).status_code,
                403,
            )

        # Admin approves correction
        r_app = self.client.post(
            f'/api/admin/correction-requests/{req_id}/decision',
            headers=self._auth_headers(self.admin_token),
            json={'decision': 'approve'},
        )
        self.assertEqual(r_app.status_code, 200, r_app.get_data(as_text=True))

        # Repeated decision prevented (409)
        r_repeat = self.client.post(
            f'/api/admin/correction-requests/{req_id}/decision',
            headers=self._auth_headers(self.admin_token),
            json={'decision': 'approve'},
        )
        self.assertEqual(r_repeat.status_code, 409)

        # KPI returned to baseline
        dash_after = self.client.get('/api/admin/dashboard', headers=self._auth_headers(self.admin_token)).get_json()
        self.assertEqual(dash_after['overview']['pending_corrections_count'], base_pending)

        # Verify updated metadata, preserved evidence, and audit history
        live = db_service.find_one('infrastructure_reports', {'_id': rep_id})
        self.assertEqual(live['metadata']['location_name'], 'Ngong Road Junction Mall Entry')
        self.assertAlmostEqual(live['latitude'], -1.2995, places=4)
        self.assertAlmostEqual(live['longitude'], 36.7625, places=4)
        # Protected fields strictly untouched
        self.assertEqual(live['status'], 'Received')
        self.assertEqual(live['metadata']['defect_class'], 'Pothole')
        self.assertAlmostEqual(live['metadata']['report_rvsi'], 78.4, places=2)
        self.assertEqual(live['metadata']['physical_engineering_assessment']['physical_severity'], 'High')
        self.assertEqual(live['metadata']['inspection_notebook']['notes'], 'Initial field note')
        self.assertEqual(len(db_service.find('submitted_images', {'report_id': rep_id})), 1)
        # Audit history preserves original coordinates & admin metadata
        hist = live['metadata'].get('correction_history', [])
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]['decision'], 'Approved')
        self.assertAlmostEqual(hist[0]['original_values']['latitude'], -1.2921, places=4)
        self.assertEqual(hist[0]['reviewed_by_name'], 'Correction Admin')

        # Infrastructure Map synchronized to approved coordinates
        map_pts = self.client.get('/api/reports/map').get_json()['points']
        pt = [p for p in map_pts if p['report_id'] == rep_id][0]
        self.assertAlmostEqual(pt['latitude'], -1.2995, places=4)
        self.assertAlmostEqual(pt['longitude'], 36.7625, places=4)
        self.assertEqual(pt['location_name'], 'Ngong Road Junction Mall Entry')

        # Citizen received approval notification
        cit_notifs = self.client.get('/api/users/notifications', headers=self._auth_headers(self.citizen1_token)).get_json()['notifications']
        self.assertTrue(any(n.get('event_type') == 'correction_approved' and n.get('report_id') == rep_id for n in cit_notifs))

    def test_03_admin_rejection_mandatory_reason_and_citizen_notification(self):
        rep_id = self._seed_report(status='Received')
        r_sub = self.client.post(
            f'/api/reports/{rep_id}/correction-requests',
            headers=self._auth_headers(self.citizen1_token),
            json={'description': 'Completely different road defect description.', 'reason': 'Updating text'},
        )
        self.assertEqual(r_sub.status_code, 201)
        req_id = r_sub.get_json()['correction_request']['request_id']

        # Reject without reason -> 400
        r_no_reason = self.client.post(
            f'/api/admin/correction-requests/{req_id}/decision',
            headers=self._auth_headers(self.admin_token),
            json={'decision': 'reject', 'rejection_reason': ''},
        )
        self.assertEqual(r_no_reason.status_code, 400)

        # Reject with valid explanation -> 200
        explanation = 'Proposed description contradicts the submitted photographic evidence.'
        r_rej = self.client.post(
            f'/api/admin/correction-requests/{req_id}/decision',
            headers=self._auth_headers(self.admin_token),
            json={'decision': 'reject', 'rejection_reason': explanation},
        )
        self.assertEqual(r_rej.status_code, 200)

        # Original report remains untouched
        live = db_service.find_one('infrastructure_reports', {'_id': rep_id})
        self.assertEqual(live['description'], 'Original pothole description on outer lane.')

        # Citizen notification contains explanation
        cit_notifs = self.client.get('/api/users/notifications', headers=self._auth_headers(self.citizen1_token)).get_json()['notifications']
        rej_notifs = [n for n in cit_notifs if n.get('event_type') == 'correction_rejected' and n.get('report_id') == rep_id]
        self.assertEqual(len(rej_notifs), 1)
        self.assertIn(explanation, rej_notifs[0]['message'])

    def test_04_geographic_integrity_on_verified_under_review_resolved_and_stale_requests(self):
        # 1) Verified report: >25m relocation blocked (409), <=25m minor refinement allowed (201)
        ver_id = self._seed_report(status='Verified', lat=-1.292100, lng=36.821900)
        r_far = self.client.post(
            f'/api/reports/{ver_id}/correction-requests',
            headers=self._auth_headers(self.citizen1_token),
            json={'latitude': -1.300000, 'longitude': 36.830000, 'reason': 'Trying to move verified pin 1km away'},
        )
        self.assertEqual(r_far.status_code, 409)

        r_near = self.client.post(
            f'/api/reports/{ver_id}/correction-requests',
            headers=self._auth_headers(self.citizen1_token),
            json={'latitude': -1.292150, 'longitude': 36.821950, 'reason': 'Minor 8m pin refinement to exact lane'},
        )
        self.assertEqual(r_near.status_code, 201)

        # 2) Resolved report: ANY coordinate change blocked (409), text clarification allowed (201)
        res_id = self._seed_report(status='Resolved', lat=-1.292100, lng=36.821900)
        r_res_geo = self.client.post(
            f'/api/reports/{res_id}/correction-requests',
            headers=self._auth_headers(self.citizen1_token),
            json={'latitude': -1.292110, 'longitude': 36.821910, 'reason': 'Adjusting pin on closed case'},
        )
        self.assertEqual(r_res_geo.status_code, 409)

        r_res_txt = self.client.post(
            f'/api/reports/{res_id}/correction-requests',
            headers=self._auth_headers(self.citizen1_token),
            json={'landmark': 'Adjacent to footbridge ramp', 'reason': 'Clarifying landmark spelling'},
        )
        self.assertEqual(r_res_txt.status_code, 201)

        # 3) Stale-request protection: submitted on Received, then report becomes Verified before Admin approves
        stale_id = self._seed_report(status='Received', lat=-1.292100, lng=36.821900)
        r_stale_sub = self.client.post(
            f'/api/reports/{stale_id}/correction-requests',
            headers=self._auth_headers(self.citizen1_token),
            json={'latitude': -1.305000, 'longitude': 36.835000, 'reason': 'Relocating before verification'},
        )
        self.assertEqual(r_stale_sub.status_code, 201)
        stale_req_id = r_stale_sub.get_json()['correction_request']['request_id']

        # Engineer verifies report in the meantime
        db_service.update_one('infrastructure_reports', {'_id': stale_id}, {'status': 'Verified'})

        r_stale_app = self.client.post(
            f'/api/admin/correction-requests/{stale_req_id}/decision',
            headers=self._auth_headers(self.admin_token),
            json={'decision': 'approve'},
        )
        self.assertEqual(r_stale_app.status_code, 409)

    def test_05_frontend_modals_diff_minimap_and_mobile_css_verification(self):
        # 1) HTML modal & KPI presence + zero file-upload input in Citizen correction modal
        html = (REPO_ROOT / 'frontend' / 'index.html').read_text(encoding='utf-8')
        for required_id in (
            'kpiPendingCorrectionsCard',
            'dashPendingCorrections',
            'adminCorrectionsQueueCard',
            'citizenCorrectionModal',
            'adminCorrectionReviewModal',
            'adminCorrectionMiniMap',
            'btnFinalApproveCorrection',
            'btnFinalRejectCorrection',
        ):
            self.assertIn(f'id="{required_id}"', html)

        # Ensure citizen correction modal does NOT contain any file upload input
        cit_modal_match = re.search(
            r'id="citizenCorrectionModal".*?id="adminCorrectionReviewModal"',
            html,
            flags=re.S,
        )
        self.assertIsNotNone(cit_modal_match)
        self.assertNotIn('type="file"', cit_modal_match.group(0))

        # 2) Scoped mobile-responsive CSS verification
        css = (REPO_ROOT / 'frontend' / 'css' / 'components.css').read_text(encoding='utf-8')
        for snippet in (
            'body.correction-modal-open',
            'max-width: 900px',
            'max-height: 85vh',
            '@media (max-width: 640px)',
            'min-height: 44px',
            'aspect-ratio: 4 / 3',
        ):
            self.assertIn(snippet, css)

        # 3) JS syntax check & modal diff/map omission check via Node.js
        node_bin = shutil.which('node')
        if not node_bin:
            self.skipTest('Node.js not available')

        for rel in ('frontend/js/api.js', 'frontend/js/app.js'):
            p = subprocess.run([node_bin, '--check', str(REPO_ROOT / rel)], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)

        js_harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const src = fs.readFileSync('frontend/js/app.js', 'utf8');
const els = {};
function mk(id) {
  const classes = new Set();
  return {
    id, innerHTML: '', textContent: '', value: '', src: '',
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, force) => (force === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (force ? classes.add(c) : classes.delete(c))),
      contains: (c) => classes.has(c),
    },
    addEventListener() {},
    focus() {},
  };
}
const document = {
  body: mk('body'),
  getElementById: (id) => (els[id] || (els[id] = mk(id))),
  querySelectorAll: () => [],
  addEventListener() {},
};
const sandbox = {
  document,
  window: { Api: { resolveImageUrl: (u) => u } },
  console,
  Date,
  setTimeout: () => 0,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(src, sandbox);

const App = sandbox.window.App;
App.adminCorrectionItems = [
  {
    request_id: 'corr_text_only',
    report_id: 'rep_1',
    display_id: 'REP-2026-0001',
    status: 'Pending',
    changed_fields: ['location_name'],
    has_coordinate_change: false,
    original_values: { location_name: 'Old Rd', description: 'Same desc' },
    proposed_values: { location_name: 'New Rd', description: 'Same desc' },
    field_labels: { location_name: 'Location / Road Name', description: 'Defect Description' },
    reason: 'Corrected road spelling',
    created_at: '2026-11-28T10:00:00Z',
    report_context: { display_id: 'REP-2026-0001', lifecycle_status: 'Received', asset_type: 'Road / Pavement', defect_class: 'Pothole', citizen_name: 'Jane' },
  },
  {
    request_id: 'corr_with_geo',
    report_id: 'rep_2',
    display_id: 'REP-2026-0002',
    status: 'Pending',
    changed_fields: ['latitude', 'longitude'],
    has_coordinate_change: true,
    distance_meters: 42.5,
    original_values: { latitude: -1.29, longitude: 36.82 },
    proposed_values: { latitude: -1.2904, longitude: 36.8203 },
    field_labels: { latitude: 'Latitude', longitude: 'Longitude' },
    reason: 'Refined pin location',
    created_at: '2026-11-28T10:05:00Z',
    report_context: { display_id: 'REP-2026-0002', lifecycle_status: 'Received', asset_type: 'Road / Pavement', defect_class: 'Crack', citizen_name: 'John' },
  }
];

// Case 1: Text-only -> diff shows ONLY location_name, map section is hidden
App.openAdminCorrectionModal('corr_text_only');
assert(els['admCorrDiffContainer'].innerHTML.includes('Old Rd'), 'Old value missing');
assert(els['admCorrDiffContainer'].innerHTML.includes('New Rd'), 'New value missing');
assert(!els['admCorrDiffContainer'].innerHTML.includes('Same desc'), 'Unchanged field must not be shown');
assert(els['admCorrMapSection'].classList.contains('hidden'), 'Map section must be omitted when coordinates unchanged');
assert(document.body.classList.contains('correction-modal-open'), 'Body scroll lock must activate');

// Case 2: Coordinate change -> map section visible with distance badge
App.openAdminCorrectionModal('corr_with_geo');
assert(!els['admCorrMapSection'].classList.contains('hidden'), 'Map section must appear when coordinates changed');
assert(els['admCorrDistanceBadge'].textContent.includes('42.5 m'), 'Distance badge missing');

App.closeAdminCorrectionModal();
assert(!document.body.classList.contains('correction-modal-open'), 'Body scroll lock must clear on close');
console.log('OK_CORRECTION_UI_VERIFIED');
"""
        proc = subprocess.run([node_bin, '-e', js_harness], cwd=str(REPO_ROOT), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertIn('OK_CORRECTION_UI_VERIFIED', proc.stdout)


if __name__ == '__main__':
    unittest.main()
