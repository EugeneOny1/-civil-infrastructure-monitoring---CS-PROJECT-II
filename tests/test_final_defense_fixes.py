"""
Targeted Regression Tests for Final Pre-Defense P0, P1, and P2 Fixes:
- P0: Citizen Request Correction modal lookup via App.citizenReports (no stale trackingItems)
- P0: Mobile notification dropdown viewport-safe positioning across 320/360/390/430px & desktop preservation
- P1: Engineer verification eligibility (Rejected/Verified -> 409; Pending -> 200; disabled grey Verify button)
- P2: Multi-class defect display in Engineer Defect Review (display-only, zero RVSI/V2.1 math changes)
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


class TestFinalDefenseFixes(unittest.TestCase):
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
            'p1.admin@infravision.test',
            'p1.jecton@infravision.test',
        }
        user_ids = set(getattr(self, 'created_user_ids', []))
        for u in db_service.find('users', {}):
            if str(u.get('email') or '').lower() in test_emails:
                uid = str(u.get('_id') or u.get('user_id') or '')
                if uid:
                    user_ids.add(uid)
        for uid in user_ids:
            db_service.delete_one('users', {'_id': uid})
            db_service.delete_many('citizen_notifications', {'user_id': uid})

    def setUp(self):
        self.created_user_ids = []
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

    def test_01_p0_citizen_correction_modal_uses_citizen_reports_state(self):
        """P0: openCitizenCorrectionModal locates report from this.citizenReports and prefills fields."""
        js = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const src = fs.readFileSync('frontend/js/app.js', 'utf8');
const els = {};
const toasts = [];
function mk(id) {
  const classes = new Set();
  return {
    id, innerHTML: '', textContent: '', value: '', style: {},
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (f ? classes.add(c) : classes.delete(c))),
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
const sandbox = { document, window: {}, console, Date, setTimeout: () => 0 };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(src, sandbox);

const App = sandbox.window.App;
App.showToast = (msg, isErr) => toasts.push({ msg, isErr: Boolean(isErr) });
// Populate citizenReports exactly as loadTrackingData() does; leave trackingItems undefined
App.citizenReports = [
  {
    report: {
      _id: 'rep_onyi_01',
      display_id: 'REP-2026-ONY1',
      status: 'Received',
      description: 'Large pothole near stage',
      latitude: -1.2921,
      longitude: 36.8219,
      metadata: { location_name: 'Ngong Road KM 3', landmark: 'Opposite Prestige' }
    }
  }
];

App.openCitizenCorrectionModal('rep_onyi_01');
assert.strictEqual(toasts.length, 0, 'Must not show error toast: ' + JSON.stringify(toasts));
assert(els['citizenCorrectionModal'].classList.contains('active'), 'Modal must open');
assert.strictEqual(els['citCorrLocation'].value, 'Ngong Road KM 3');
assert.strictEqual(els['citCorrLandmark'].value, 'Opposite Prestige');
assert.strictEqual(els['citCorrDescription'].value, 'Large pothole near stage');
assert.strictEqual(els['citCorrLat'].value, '-1.292100');
assert.strictEqual(els['citCorrLng'].value, '36.821900');
console.log('OK_P0_CORRECTION_MODAL');
"""
        out = self._run_node(js)
        self.assertIn('OK_P0_CORRECTION_MODAL', out)

    def test_02_p0_mobile_notification_dropdown_positioning_and_css(self):
        """P0: Mobile notification dropdown fits 320/360/390/430px viewports without left-edge clipping."""
        main_css = (REPO_ROOT / 'frontend' / 'css' / 'main.css').read_text(encoding='utf-8')
        comp_css = (REPO_ROOT / 'frontend' / 'css' / 'components.css').read_text(encoding='utf-8')

        # Ensure conflicting global !important rule no longer forces notification dropdown right: 0
        self.assertNotIn('.notification-dropdown-menu {\n    max-width: calc(100vw - 24px) !important;\n    right: 0 !important;', main_css)

        # Ensure mobile viewport-safe rules exist in components.css
        for rule in (
            '@media (max-width: 768px)',
            'position: fixed;',
            'left: 12px;',
            'right: 12px;',
            'max-width: calc(100vw - 24px);',
            'max-height: calc(100dvh - 140px);',
            'min-height: 44px;',
            'overflow-wrap: anywhere;',
        ):
            self.assertIn(rule, comp_css)

        # Verify dynamic mobile top calculation across 320, 360, 390, 430px and desktop reset
        js = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const src = fs.readFileSync('frontend/js/app.js', 'utf8');
const els = {};
const listeners = {};
function mk(id) {
  const classes = new Set(id === 'notificationDropdown' ? ['hidden'] : []);
  return {
    id, style: {},
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (f ? classes.add(c) : classes.delete(c))),
      contains: (c) => classes.has(c),
    },
    getBoundingClientRect: () => ({ bottom: 118, left: 72, right: 112 }),
    addEventListener: (evt, fn) => { listeners[id + ':' + evt] = fn; },
    contains: () => false,
  };
}
const winListeners = {};
const windowObj = {
  innerWidth: 360,
  innerHeight: 740,
  addEventListener: (evt, fn) => { winListeners[evt] = fn; },
};
const document = {
  body: mk('body'),
  getElementById: (id) => (els[id] || (els[id] = mk(id))),
  querySelectorAll: () => [],
  addEventListener() {},
};
const sandbox = { document, window: windowObj, console, Date, setTimeout: () => 0 };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(src, sandbox);

const App = sandbox.window.App;
App.loadNotifications = () => {};
App.bindAuthEvents();

const clickBell = listeners['btnNotificationBell:click'];
assert(typeof clickBell === 'function', 'Bell click handler must be bound');

for (const vw of [320, 360, 390, 430]) {
  windowObj.innerWidth = vw;
  els['notificationDropdown'].classList.add('hidden');
  clickBell({ stopPropagation() {} });
  assert(!els['notificationDropdown'].classList.contains('hidden'), 'Dropdown should open at ' + vw);
  assert.strictEqual(els['notificationDropdown'].style.top, '126px', 'Mobile top should sit 8px below bell at ' + vw);
}

// Desktop (>768px) resets inline top so desktop absolute right:0 layout is untouched
windowObj.innerWidth = 1280;
els['notificationDropdown'].classList.add('hidden');
clickBell({ stopPropagation() {} });
assert.strictEqual(els['notificationDropdown'].style.top, '', 'Desktop must clear inline top');
console.log('OK_P0_MOBILE_NOTIF');
"""
        out = self._run_node(js)
        self.assertIn('OK_P0_MOBILE_NOTIF', out)

    def test_03_p1_engineer_verification_eligibility_backend_and_ui(self):
        """P1: Rejected and already-verified Engineers cannot be verified (409); only Pending can be verified (200)."""
        admin_id = str(db_service.insert('users', {
            'name': 'Gov Admin',
            'email': 'p1.admin@infravision.test',
            'password_hash': 'hashed',
            'role': 'admin',
            'verification_status': 'verified',
            'two_factor_enabled': True,
        }))
        self.created_user_ids.append(admin_id)
        admin_token = self._make_token({
            'user_id': admin_id,
            'email': 'p1.admin@infravision.test',
            'role': 'admin',
            'name': 'Gov Admin',
            'verification_status': 'verified',
        })

        # 1) Register applicant -> Pending
        reg = self.client.post('/api/auth/register', json={
            'name': 'Jecton Onyango',
            'email': 'p1.jecton@infravision.test',
            'password': 'StrongPassword1!',
            'role': 'engineer',
            'engineering_category': 'Professional Engineer',
            'professional_reg_no': 'A96501',
            'organization': 'Demo Civil Works',
        })
        self.assertEqual(reg.status_code, 201, reg.get_data(as_text=True))
        eng_id = reg.get_json()['user']['user_id']
        eng_token = reg.get_json()['token']
        self.created_user_ids.append(eng_id)

        # 2) Admin rejects application
        rej = self.client.put(
            f'/api/admin/users/{eng_id}/verify',
            headers=self._auth_headers(admin_token),
            json={'status': 'rejected', 'rejection_reason': 'EBK number appears incorrect'},
        )
        self.assertEqual(rej.status_code, 200)

        # 3) Direct API attempt to verify a REJECTED applicant -> 409 Conflict
        premature = self.client.put(
            f'/api/admin/users/{eng_id}/verify',
            headers=self._auth_headers(admin_token),
            json={'status': 'verified'},
        )
        self.assertEqual(premature.status_code, 409)
        self.assertIn('rejected', premature.get_json()['error'].lower())

        # 4) Editing ordinary profile details without explicit resubmission does NOT unlock verification
        prof_edit = self.client.put(
            '/api/auth/profile',
            headers=self._auth_headers(eng_token),
            json={'name': 'Jecton Onyango', 'organization': 'Updated Works'},
        )
        self.assertEqual(prof_edit.status_code, 200)
        still_blocked = self.client.put(
            f'/api/admin/users/{eng_id}/verify',
            headers=self._auth_headers(admin_token),
            json={'status': 'verified'},
        )
        self.assertEqual(still_blocked.status_code, 409)

        # Rejected applicant still blocked (403) from Engineer-only routes
        self.assertEqual(
            self.client.get('/api/reviews/reports', headers=self._auth_headers(eng_token)).status_code,
            403,
        )

        # 5) Explicit resubmission returns application to Pending (never auto-approves)
        reapply = self.client.post(
            '/api/auth/engineer/reapply',
            headers=self._auth_headers(eng_token),
            json={
                'name': 'Jecton Onyango',
                'engineering_category': 'Professional Engineer',
                'professional_reg_no': 'A96502',
                'organization': 'Updated Works',
            },
        )
        self.assertEqual(reapply.status_code, 200)
        self.assertEqual(reapply.get_json()['user']['verification_status'], 'pending')

        # 6) Pending application can now be legitimately verified -> 200
        verify_ok = self.client.put(
            f'/api/admin/users/{eng_id}/verify',
            headers=self._auth_headers(admin_token),
            json={'status': 'verified'},
        )
        self.assertEqual(verify_ok.status_code, 200)

        # 7) Redundant verification on already-verified account -> 409 Conflict
        redundant = self.client.put(
            f'/api/admin/users/{eng_id}/verify',
            headers=self._auth_headers(admin_token),
            json={'status': 'verified'},
        )
        self.assertEqual(redundant.status_code, 409)
        self.assertIn('already verified', redundant.get_json()['error'].lower())

        # Rejection history preserved
        u_doc = db_service.find_one('users', {'_id': eng_id})
        self.assertEqual(len(u_doc.get('rejection_history', [])), 1)

        # Frontend UI source check: disabled grey Verify button + hint for rejected status
        app_js = (REPO_ROOT / 'frontend' / 'js' / 'app.js').read_text(encoding='utf-8')
        self.assertIn('btn-action-verify-disabled', app_js)
        self.assertIn('Awaiting corrected application', app_js)

    def test_04_p2_multiclass_defect_display_preserves_rvsi_and_single_class_cleanliness(self):
        """P2: Multi-class display shows primary + deduplicated secondary categories without changing V2.1 or RVSI."""
        # Confirm V2.1 inference thresholds unchanged
        self.assertEqual(inference_service.confidence_threshold, 0.30)
        self.assertEqual(inference_service.iou_threshold, 0.50)
        self.assertEqual(inference_service.model_version, 'ssd_mobilenet_v2_lr00015_step1500_v2_1')

        js = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const src = fs.readFileSync('frontend/js/review.js', 'utf8');
const els = {};
function mk(id) {
  const classes = new Set(id === 'reviewAdditionalClassesRow' ? ['hidden'] : []);
  return {
    id, textContent: '', innerHTML: '',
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
vm.runInContext(src + '\nthis.__Review = Review;', sandbox);

const Review = sandbox.__Review;
Review.drawReviewCanvas = () => {};

// Case 1: Multi-class image (Pothole primary + Crack + duplicate Pothole)
Review.updateTelemetryAndCanvas('/api/reports/images/test.jpg', {
  class_name: 'Pothole',
  detected_classes: ['Pothole', 'Crack', 'Pothole', 'Surface deterioration'],
  confidence: 0.88,
  relative_severity: 'Critical',
  rvsi_score: 74.2,
  area_percentage: 22.5,
  detections: [
    { class_name: 'Pothole', confidence: 0.88 },
    { class_name: 'Crack', confidence: 0.61 },
    { class_name: 'Surface deterioration', confidence: 0.45 },
  ],
});
assert.strictEqual(els['reviewPredictedClass'].textContent, 'Pothole');
assert(!els['reviewAdditionalClassesRow'].classList.contains('hidden'), 'Additional classes row must be visible');
assert.strictEqual(els['reviewAdditionalClasses'].textContent, 'Crack, Surface deterioration');
assert(els['reviewCalculatedSeverity'].textContent.includes('RVSI: 74.2'), 'RVSI must remain identical');

// Case 2: Single-class image -> secondary row stays hidden
Review.updateTelemetryAndCanvas('/api/reports/images/test2.jpg', {
  class_name: 'Crack',
  detected_classes: ['Crack'],
  confidence: 0.72,
  relative_severity: 'Moderate',
  rvsi_score: 34.5,
  area_percentage: 9.0,
  detections: [{ class_name: 'Crack', confidence: 0.72 }],
});
assert.strictEqual(els['reviewPredictedClass'].textContent, 'Crack');
assert(els['reviewAdditionalClassesRow'].classList.contains('hidden'), 'Additional classes row must stay hidden for single class');
console.log('OK_P2_MULTICLASS_DISPLAY');
"""
        out = self._run_node(js)
        self.assertIn('OK_P2_MULTICLASS_DISPLAY', out)


if __name__ == '__main__':
    unittest.main()
