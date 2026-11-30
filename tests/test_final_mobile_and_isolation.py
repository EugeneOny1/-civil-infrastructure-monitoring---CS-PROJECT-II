"""
Targeted Regression Tests for Final Mobile UX, Report Correction, AI Presentation,
and Cross-Account Session-Isolation Stabilization:
1. P0: Mobile Request Correction modal flexbox scrolling & Tag Location reuse (keeping road name separate)
2. P0: Two independent Citizen correction requests (Report A & Report B) + Admin approve/reject & KPI
3. P1: Expandable View Detection Details replaces 4 red severity badges for Citizen & Engineer (image/boxes untouched)
4. P1: Cross-account draft/result/tracking/notification isolation across logout, login & stale async responses
5. P1: Mobile My Reports layout (no page overflow, preserves expanded detail) & notification history scroll lock
"""

import shutil
import subprocess
import unittest
from pathlib import Path

from backend.app import create_app
from backend.app.services.database import db_service
from backend.app.services.inference import inference_service
from backend.app.utils.auth_helpers import create_access_token

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestFinalMobileAndIsolation(unittest.TestCase):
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
            'stab.admin@infravision.test',
            'stab.onyi@infravision.test',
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
            for col in ('submitted_images', 'ai_assessments', 'report_correction_requests', 'citizen_notifications'):
                db_service.delete_many(col, {'report_id': rid})

        for uid in user_ids:
            db_service.delete_one('users', {'_id': uid})
            db_service.delete_many('citizen_notifications', {'user_id': uid})
            db_service.delete_many('report_correction_requests', {'requested_by_id': uid})

    def setUp(self):
        self.created_user_ids = []
        self.created_report_ids = []
        self._cleanup_isolated_records()

    def tearDown(self):
        self._cleanup_isolated_records()

    def _run_node(self, script: str) -> str:
        node_bin = shutil.which('node')
        if not node_bin:
            self.skipTest('Node.js runtime not available')
        proc = subprocess.run(
            [node_bin, '-e', script],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return proc.stdout.strip()

    def test_01_p0_mobile_correction_modal_scroll_and_tag_location_reuse(self):
        css = (REPO_ROOT / 'frontend' / 'css' / 'components.css').read_text(encoding='utf-8')
        html = (REPO_ROOT / 'frontend' / 'index.html').read_text(encoding='utf-8')

        self.assertIn('class="correction-modal-form"', html)
        self.assertIn('id="btnCitCorrTagLocation"', html)
        for rule in (
            '.correction-modal-form',
            'min-height: 0;',
            'height: 100dvh;',
            'max-height: calc(100dvh - 16px);',
            'overscroll-behavior: contain;',
        ):
            self.assertIn(rule, css)

        # Verify Tag Location callback updates lat/lng without overwriting road name
        js = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const subSrc = fs.readFileSync('frontend/js/submission.js', 'utf8');
const appSrc = fs.readFileSync('frontend/js/app.js', 'utf8');
const els = {};
const listeners = {};
function mk(id) {
  const classes = new Set();
  return {
    id, value: '', textContent: '', innerHTML: '', style: {}, dataset: {},
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (f ? classes.add(c) : classes.delete(c))),
      contains: (c) => classes.has(c),
    },
    addEventListener: (evt, fn) => { listeners[id + ':' + evt] = fn; },
    focus() {},
  };
}
const document = {
  body: mk('body'),
  getElementById: (id) => (els[id] || (els[id] = mk(id))),
  querySelectorAll: () => [],
  addEventListener() {},
};
const windowObj = { addEventListener() {} };
const sandbox = { document, window: windowObj, console, Date, setTimeout: () => 0 };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(subSrc, sandbox);
vm.runInContext(appSrc, sandbox);

const App = sandbox.window.App;
const Submission = sandbox.window.Submission;
App.showToast = () => {};
App.bindCorrectionWorkflowEvents();

document.getElementById('citCorrLocation').value = 'Denis Pritt Road, Nairobi';
document.getElementById('citCorrLat').value = '-1.285065';
document.getElementById('citCorrLng').value = '36.793161';

// Open Tag Location from correction modal
listeners['btnCitCorrTagLocation:click']();
assert(els['locationPickerModal'].classList.contains('active'), 'Location picker modal must open');
assert.strictEqual(Submission.activeLocationTarget, 'callback');

// User moves pin and confirms
Submission.tempCoordinates = { latitude: -1.286123, longitude: 36.794456 };
Submission.confirmPickedLocation();

assert.strictEqual(els['citCorrLat'].value, '-1.286123');
assert.strictEqual(els['citCorrLng'].value, '36.794456');
assert.strictEqual(els['citCorrLocation'].value, 'Denis Pritt Road, Nairobi', 'Road name must NOT be silently overwritten');
assert(!els['locationPickerModal'].classList.contains('active'), 'Location picker must close after confirm');
console.log('OK_TAG_LOCATION_REUSE');
"""
        out = self._run_node(js)
        self.assertIn('OK_TAG_LOCATION_REUSE', out)

    def test_02_p0_two_independent_citizen_correction_requests_and_admin_review(self):
        admin_id = str(db_service.insert('users', {
            'name': 'Stab Admin',
            'email': 'stab.admin@infravision.test',
            'password_hash': 'hashed',
            'role': 'admin',
            'verification_status': 'verified',
            'two_factor_enabled': True,
        }))
        onyi_id = str(db_service.insert('users', {
            'name': 'Onyi Demo',
            'email': 'stab.onyi@infravision.test',
            'password_hash': 'hashed',
            'role': 'citizen',
            'verification_status': 'verified',
            'two_factor_enabled': False,
        }))
        self.created_user_ids.extend([admin_id, onyi_id])
        admin_token = self._make_token({'user_id': admin_id, 'email': 'stab.admin@infravision.test', 'role': 'admin', 'name': 'Stab Admin', 'verification_status': 'verified'})
        onyi_token = self._make_token({'user_id': onyi_id, 'email': 'stab.onyi@infravision.test', 'role': 'citizen', 'name': 'Onyi Demo', 'verification_status': 'verified'})

        rep_a = str(db_service.insert('infrastructure_reports', {
            'user_id': onyi_id, 'status': 'Received', 'description': 'Report A original',
            'latitude': -1.2850, 'longitude': 36.7931, 'date_submitted': '2026-11-30T08:00:00Z',
            'metadata': {'display_id': 'REP-2026-AAA1', 'location_name': 'Denis Pritt Rd', 'asset_type': 'Road / Pavement', 'defect_class': 'Pothole', 'relative_severity': 'Critical', 'report_rvsi': 72.1, 'latitude': -1.2850, 'longitude': 36.7931},
        }))
        rep_b = str(db_service.insert('infrastructure_reports', {
            'user_id': onyi_id, 'status': 'Received', 'description': 'Report B original',
            'latitude': -1.3001, 'longitude': 36.7801, 'date_submitted': '2026-11-30T08:05:00Z',
            'metadata': {'display_id': 'REP-2026-BBB2', 'location_name': 'Ngong Rd KM 2', 'asset_type': 'Road / Pavement', 'defect_class': 'Crack', 'relative_severity': 'Moderate', 'report_rvsi': 35.0, 'latitude': -1.3001, 'longitude': 36.7801},
        }))
        self.created_report_ids.extend([rep_a, rep_b])

        base_pending = self.client.get('/api/admin/dashboard', headers=self._auth_headers(admin_token)).get_json()['overview']['pending_corrections_count']

        r1 = self.client.post(f'/api/reports/{rep_a}/correction-requests', headers=self._auth_headers(onyi_token), json={
            'location_name': 'Denis Pritt Rd near State House Gate',
            'reason': 'Refining exact landmark on Report A',
        })
        r2 = self.client.post(f'/api/reports/{rep_b}/correction-requests', headers=self._auth_headers(onyi_token), json={
            'latitude': -1.3005, 'longitude': 36.7809,
            'reason': 'Adjusting pin on Report B',
        })
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r2.status_code, 201)
        req_a_id = r1.get_json()['correction_request']['request_id']
        req_b_id = r2.get_json()['correction_request']['request_id']
        self.assertNotEqual(req_a_id, req_b_id)

        # KPI reflects +2 pending
        mid_pending = self.client.get('/api/admin/dashboard', headers=self._auth_headers(admin_token)).get_json()['overview']['pending_corrections_count']
        self.assertEqual(mid_pending, base_pending + 2)

        # Admin approves A and rejects B
        self.assertEqual(self.client.post(f'/api/admin/correction-requests/{req_a_id}/decision', headers=self._auth_headers(admin_token), json={'decision': 'approve'}).status_code, 200)
        self.assertEqual(self.client.post(f'/api/admin/correction-requests/{req_b_id}/decision', headers=self._auth_headers(admin_token), json={'decision': 'reject', 'rejection_reason': 'Original pin matches street view'}).status_code, 200)

        # Verify A updated & B untouched, and RVSI/class preserved on both
        live_a = db_service.find_one('infrastructure_reports', {'_id': rep_a})
        live_b = db_service.find_one('infrastructure_reports', {'_id': rep_b})
        self.assertEqual(live_a['metadata']['location_name'], 'Denis Pritt Rd near State House Gate')
        self.assertAlmostEqual(live_a['metadata']['report_rvsi'], 72.1, places=2)
        self.assertAlmostEqual(live_b['latitude'], -1.3001, places=4)
        self.assertEqual(live_b['metadata']['location_name'], 'Ngong Rd KM 2')

        # KPI back to baseline
        end_pending = self.client.get('/api/admin/dashboard', headers=self._auth_headers(admin_token)).get_json()['overview']['pending_corrections_count']
        self.assertEqual(end_pending, base_pending)

    def test_03_p1_expandable_detection_details_replaces_red_badges_citizen_and_engineer(self):
        self.assertEqual(inference_service.confidence_threshold, 0.30)
        self.assertEqual(inference_service.iou_threshold, 0.50)

        js = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const subSrc = fs.readFileSync('frontend/js/submission.js', 'utf8');
const revSrc = fs.readFileSync('frontend/js/review.js', 'utf8');
const els = {};
function mk(id) {
  const classes = new Set();
  return {
    id, textContent: '', innerHTML: '', style: {}, className: '',
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
    },
  };
}
const document = {
  getElementById: (id) => (els[id] || (els[id] = mk(id))),
  querySelectorAll: () => [],
};
const sandbox = { document, window: {}, console };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(subSrc, sandbox);
vm.runInContext(revSrc + '\nthis.__Review = Review;', sandbox);

const Submission = sandbox.window.Submission;
const Review = sandbox.__Review;
Submission.drawBoundingBoxOnCanvas = () => {};
Review.drawReviewCanvas = () => {};

const fourPotholes = {
  defect_class: 'Pothole',
  class_name: 'Pothole',
  detected_classes: ['Pothole', 'Crack'],
  confidence: 0.59,
  confidence_score: 0.59,
  relative_severity: 'Critical',
  rvsi_score: 68.4,
  area_percentage: 24.0,
  detections: [
    { class_name: 'Pothole', confidence: 0.59, severity: 'Critical' },
    { class_name: 'Pothole', confidence: 0.50, severity: 'Critical' },
    { class_name: 'Pothole', confidence: 0.36, severity: 'Low' },
    { class_name: 'Crack', confidence: 0.35, severity: 'Critical' },
  ],
};

// Citizen rendering
Submission.resultPhotos = [{ image: { url: '/api/reports/images/a.jpg' }, assessment: fourPotholes }];
Submission.selectCitizenResultPhoto(0);
const citHtml = els['multiDetectionsList'].innerHTML;
assert(citHtml.includes('<details class="detection-details-accordion">'), 'Citizen must use collapsed details accordion');
assert(!citHtml.includes('open>'), 'Accordion must be collapsed by default');
assert(!citHtml.includes('defect-badge-pill'), 'Old red severity badges must be gone');
assert(citHtml.includes('View Detection Details (4 accepted)'), 'Count of accepted detections missing');
assert(citHtml.includes('Pothole #1') && citHtml.includes('59% confidence'));
assert(citHtml.includes('Crack #1') && citHtml.includes('35% confidence'));
assert.strictEqual(els['resDefectClass'].textContent, 'Pothole');
assert.strictEqual(els['resAdditionalClasses'].textContent, 'Crack');
assert(!els['resAdditionalClassesRow'].classList.contains('hidden'));

// Engineer rendering consistency
Review.updateTelemetryAndCanvas('/api/reports/images/a.jpg', fourPotholes);
const engHtml = els['reviewDetectionDetailsContainer'].innerHTML;
assert(engHtml.includes('<details class="detection-details-accordion">'), 'Engineer must also use collapsed details accordion');
assert(engHtml.includes('View Detection Details (4 accepted)'));
assert(engHtml.includes('Pothole #1') && engHtml.includes('Crack #1'));
console.log('OK_EXPANDABLE_DETECTIONS');
"""
        out = self._run_node(js)
        self.assertIn('OK_EXPANDABLE_DETECTIONS', out)

    def test_04_p1_cross_account_submission_and_tracking_isolation(self):
        js = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const subSrc = fs.readFileSync('frontend/js/submission.js', 'utf8');
const appSrc = fs.readFileSync('frontend/js/app.js', 'utf8');
const els = {};
function mk(id) {
  const classes = new Set();
  return {
    id, value: '', textContent: '', innerHTML: '', style: {}, dataset: {}, disabled: false,
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (f ? classes.add(c) : classes.delete(c))),
      contains: (c) => classes.has(c),
    },
    getContext: () => ({ clearRect() {} }),
    addEventListener() {},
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
  window: { addEventListener() {}, Api: { clearSession() {}, getUser: () => null } },
  localStorage: { setItem() {}, getItem: () => null },
  sessionStorage: { setItem() {}, getItem: () => null, removeItem() {} },
  console, Date, setTimeout: () => 0,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(subSrc, sandbox);
vm.runInContext(appSrc, sandbox);

const App = sandbox.window.App;
const Submission = sandbox.window.Submission;
App.showToast = () => {};
App.navigateTo = () => {};

// Scenario A & B: Onyi enters draft + has results + tracking items
App.syncSessionIdentity({ user_id: 'usr_onyi', role: 'citizen' });
document.getElementById('defectLocation').value = 'Onyi Private Road';
document.getElementById('defectNotes').value = 'Onyi draft note';
document.getElementById('multiDetectionsList').innerHTML = '<details>Onyi result</details>';
Submission.selectedCoordinates = { latitude: -1.29, longitude: 36.82 };
Submission.resultPhotos = [{ image: { url: 'x' }, assessment: {} }];
App.citizenReports = [{ report: { _id: 'rep_onyi' } }];
const prevEpoch = App.sessionEpoch;

// Switch to Jecton (or logout)
App.routeUserAfterAuth({ user_id: 'usr_jecton', role: 'engineer', verification_status: 'pending' });
assert(App.sessionEpoch > prevEpoch, 'Session epoch must increment on account switch');
assert.strictEqual(els['defectLocation'].value, '', 'Previous draft location must be cleared');
assert.strictEqual(els['defectNotes'].value, '', 'Previous draft notes must be cleared');
assert.strictEqual(els['multiDetectionsList'].innerHTML, '', 'Previous AI results must be cleared');
assert.strictEqual(Submission.selectedCoordinates, null, 'Previous coordinates must be cleared');
assert.strictEqual(Submission.resultPhotos.length, 0, 'Previous result photos must be cleared');
assert.strictEqual(App.citizenReports.length, 0, 'Previous citizenReports must be cleared');
console.log('OK_SESSION_ISOLATION');
"""
        out = self._run_node(js)
        self.assertIn('OK_SESSION_ISOLATION', out)

    def test_05_p1_mobile_my_reports_and_notification_scrolling_css(self):
        css = (REPO_ROOT / 'frontend' / 'css' / 'components.css').read_text(encoding='utf-8')
        for snippet in (
            '#trackingLayoutContainer',
            '#trackingDetailCol',
            '#trackingTable th:nth-child(1)',
            'overscroll-behavior: contain;',
            'touch-action: pan-y;',
        ):
            self.assertIn(snippet, css)


if __name__ == '__main__':
    unittest.main()
