import io
import json
import subprocess
import unittest
from unittest.mock import patch
from PIL import Image

from backend.app import create_app
from backend.app.services.database import db_service
from backend.app.utils.auth_helpers import create_access_token


def _make_test_jpeg(color=(120, 120, 120), size=(320, 240)):
    buf = io.BytesIO()
    Image.new('RGB', size, color=color).save(buf, format='JPEG')
    buf.seek(0)
    return buf


class TestPreDefenseAuditAndRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app('testing')
        cls.app.config['TESTING'] = True
        cls.client = cls.app.test_client()

    def _make_token(self, user_dict):
        with self.app.app_context():
            return create_access_token(user_dict)

    def _cleanup_isolated_records(self):
        """Remove ONLY records created by this test class; never wipe seeded CI users or reports."""
        test_emails = {
            'admin.audit@infravision.test',
            'citizen.audit@infravision.test',
            'jecton.demo@infravision.test',
            'verified.eng@infravision.test',
            'dup.applicant@infravision.test',
            'rej.applicant@infravision.test',
            'regina.audit@infravision.test',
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
            for col in ('submitted_images', 'ai_assessments', 'engineer_reviews', 'safety_advisories', 'report_collaborators'):
                db_service.delete_many(col, {'report_id': rid})

        for uid in user_ids:
            db_service.delete_one('users', {'_id': uid})
            for col in ('notifications', 'citizen_notifications'):
                db_service.delete_many(col, {'user_id': uid})
                db_service.delete_many(col, {'recipient_id': uid})

    def setUp(self):
        self.created_user_ids = []
        self.created_report_ids = []
        self._cleanup_isolated_records()

        # Seed isolated Admin and Citizen (strictly @infravision.test domain)
        self.admin_id = db_service.insert('users', {
            'name': 'Admin Reviewer',
            'email': 'admin.audit@infravision.test',
            'password_hash': 'hashed',
            'role': 'admin',
            'verification_status': 'verified',
            'two_factor_enabled': True,
        })
        self.created_user_ids.append(str(self.admin_id))
        self.admin_token = self._make_token({
            'user_id': str(self.admin_id),
            'email': 'admin.audit@infravision.test',
            'role': 'admin',
            'name': 'Admin Reviewer',
            'verification_status': 'verified',
        })

        self.citizen_id = db_service.insert('users', {
            'name': 'Citizen Reporter',
            'email': 'citizen.audit@infravision.test',
            'password_hash': 'hashed',
            'role': 'citizen',
            'verification_status': 'verified',
            'two_factor_enabled': False,
        })
        self.created_user_ids.append(str(self.citizen_id))
        self.citizen_token = self._make_token({
            'user_id': str(self.citizen_id),
            'email': 'citizen.audit@infravision.test',
            'role': 'citizen',
            'name': 'Citizen Reporter',
            'verification_status': 'verified',
        })

    def tearDown(self):
        self._cleanup_isolated_records()

    def _auth_headers(self, token):
        return {'Authorization': f'Bearer {token}'}

    def test_01_corridor_batch_vs_multi_angle_rvsi_and_persistence(self):
        """
        Verify:
        1. Corridor batch (3 photos, 3 locations) creates 3 independent reports with single-image RVSI,
           returns ai_assessment on each item, and matches My Reports and Infrastructure Map.
        2. Same-defect multi-angle (3 photos, 1 defect) creates 1 report, stores 3 images once,
           and applies exact 0.70 * max + 0.30 * mean RVSI aggregation.
        """
        fake_inferences = [
            # Photo 1: Large high-conf Pothole -> Critical
            {
                'is_valid': True,
                'defect_class': 'Pothole',
                'detected_classes': ['Pothole'],
                'confidence_score': 0.91,
                'rvsi_score': 84.5,
                'relative_severity': 'Critical',
                'detections': [
                    {'class': 'Pothole', 'confidence': 0.91, 'bbox': [0.10, 0.10, 0.65, 0.75]}
                ],
                'inference_time_ms': 42.0,
            },
            # Photo 2: Medium Crack
            {
                'is_valid': True,
                'defect_class': 'Crack',
                'detected_classes': ['Crack'],
                'confidence_score': 0.78,
                'rvsi_score': 48.2,
                'relative_severity': 'Medium',
                'detections': [
                    {'class': 'Crack', 'confidence': 0.78, 'bbox': [0.20, 0.20, 0.45, 0.45]}
                ],
                'inference_time_ms': 38.0,
            },
            # Photo 3: Small Surface Deterioration -> Low
            {
                'is_valid': True,
                'defect_class': 'Surface Deterioration',
                'detected_classes': ['Surface Deterioration'],
                'confidence_score': 0.55,
                'rvsi_score': 18.4,
                'relative_severity': 'Low',
                'detections': [
                    {'class': 'Surface Deterioration', 'confidence': 0.55, 'bbox': [0.40, 0.40, 0.48, 0.48]}
                ],
                'inference_time_ms': 35.0,
            },
        ]

        # 1) Corridor batch submission
        with patch('backend.app.routes.reports.inference_service.detect_defects', side_effect=fake_inferences):
            res = self.client.post(
                '/api/reports',
                headers=self._auth_headers(self.citizen_token),
                data={
                    'multi_image_mode': 'multi_defect',
                    'asset_type': 'Road / Pavement',
                    'location': 'Ngong Road Corridor',
                    'latitude': '-1.3001',
                    'longitude': '36.7801',
                    'location_0': 'Ngong Rd KM 1',
                    'latitude_0': '-1.3001',
                    'longitude_0': '36.7801',
                    'location_1': 'Ngong Rd KM 2',
                    'latitude_1': '-1.3012',
                    'longitude_1': '36.7822',
                    'location_2': 'Ngong Rd KM 3',
                    'latitude_2': '-1.3025',
                    'longitude_2': '36.7845',
                    'images': [
                        (_make_test_jpeg((100, 100, 100)), 'corridor_1.jpg'),
                        (_make_test_jpeg((110, 110, 110)), 'corridor_2.jpg'),
                        (_make_test_jpeg((120, 120, 120)), 'corridor_3.jpg'),
                    ],
                },
                content_type='multipart/form-data',
            )

        self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
        payload = res.get_json()
        self.assertEqual(payload['mode'], 'batch')
        self.assertEqual(payload['total_submitted'], 3)
        self.assertEqual(len(payload['reports']), 3)

        # Verify each batch report has ai_assessment and single-image RVSI (not cross-aggregated)
        first = payload['reports'][0]
        self.assertIn('ai_assessment', first)
        self.assertEqual(first['ai_assessment']['defect_class'], 'Pothole')
        self.assertEqual(first['ai_assessment']['relative_severity'], 'Critical')
        self.assertEqual(first['report']['metadata']['aggregation_method'], 'single_image')

        # Cross-check My Reports and Map endpoints against immediate POST response
        my_reports_res = self.client.get('/api/reports', headers=self._auth_headers(self.citizen_token))
        self.assertEqual(my_reports_res.status_code, 200)
        my_reports_by_id = {
            (r.get('report_id') or r.get('_id')): r
            for r in my_reports_res.get_json()['reports']
        }

        map_res = self.client.get('/api/reports/map', headers=self._auth_headers(self.citizen_token))
        self.assertEqual(map_res.status_code, 200)
        map_by_id = {p['report_id']: p for p in map_res.get_json()['points']}

        for item in payload['reports']:
            rid = item['report_id']
            ai = item['ai_assessment']
            self.assertIn(rid, my_reports_by_id)
            self.assertIn(rid, map_by_id)
            self.assertEqual(my_reports_by_id[rid]['metadata']['defect_class'], ai['defect_class'])
            self.assertEqual(my_reports_by_id[rid]['metadata']['relative_severity'], ai['relative_severity'])
            self.assertAlmostEqual(my_reports_by_id[rid]['metadata']['report_rvsi'], ai['rvsi_score'], places=2)
            self.assertEqual(map_by_id[rid]['defect_class'], ai['defect_class'])
            self.assertEqual(map_by_id[rid]['relative_severity'], ai['relative_severity'])
            self.assertAlmostEqual(map_by_id[rid]['report_rvsi'], ai['rvsi_score'], places=2)

        # 2) Same-defect multi-angle submission (3 views of same defect -> 1 report, 3 images, 0.70*max + 0.30*mean)
        multi_angle_inferences = [
            {
                'is_valid': True,
                'defect_class': 'Pothole',
                'detected_classes': ['Pothole'],
                'confidence_score': 0.90,
                'rvsi_score': 82.0,
                'relative_severity': 'Critical',
                'detections': [{'class': 'Pothole', 'confidence': 0.90, 'bbox': [0.10, 0.10, 0.60, 0.70]}],
                'inference_time_ms': 40.0,
            },
            {
                'is_valid': True,
                'defect_class': 'Pothole',
                'detected_classes': ['Pothole'],
                'confidence_score': 0.80,
                'rvsi_score': 52.0,
                'relative_severity': 'Medium',
                'detections': [{'class': 'Pothole', 'confidence': 0.80, 'bbox': [0.20, 0.20, 0.45, 0.45]}],
                'inference_time_ms': 39.0,
            },
            {
                'is_valid': True,
                'defect_class': 'Pothole',
                'detected_classes': ['Pothole'],
                'confidence_score': 0.70,
                'rvsi_score': 31.0,
                'relative_severity': 'Medium',
                'detections': [{'class': 'Pothole', 'confidence': 0.70, 'bbox': [0.30, 0.30, 0.42, 0.42]}],
                'inference_time_ms': 37.0,
            },
        ]

        with patch('backend.app.routes.reports.inference_service.detect_defects', side_effect=multi_angle_inferences):
            ma_res = self.client.post(
                '/api/reports',
                headers=self._auth_headers(self.citizen_token),
                data={
                    'multi_image_mode': 'same_defect',
                    'asset_type': 'Road / Pavement',
                    'location': 'Langata Rd Junction',
                    'latitude': '-1.3210',
                    'longitude': '36.7910',
                    'images': [
                        (_make_test_jpeg((90, 90, 90)), 'angle_1.jpg'),
                        (_make_test_jpeg((95, 95, 95)), 'angle_2.jpg'),
                        (_make_test_jpeg((100, 100, 100)), 'angle_3.jpg'),
                    ],
                },
                content_type='multipart/form-data',
            )

        self.assertEqual(ma_res.status_code, 201, ma_res.get_data(as_text=True))
        ma_payload = ma_res.get_json()
        self.assertNotIn('is_batch', ma_payload)
        ma_id = ma_payload['report_id']
        ma_ai = ma_payload['ai_assessment']
        self.assertEqual(ma_payload['report']['metadata']['image_count'], 3)

        # Confirm each image stored exactly once for this report
        stored_imgs = db_service.find('submitted_images', {'report_id': ma_id})
        self.assertEqual(len(stored_imgs), 3)

        # Confirm exact 0.70 * max + 0.30 * mean RVSI aggregation on report metadata and Map
        obs_scores = [82.0, 52.0, 31.0]
        expected_rvsi = round(0.70 * max(obs_scores) + 0.30 * (sum(obs_scores) / len(obs_scores)), 2)
        self.assertAlmostEqual(ma_payload['report']['metadata']['report_rvsi'], expected_rvsi, places=2)
        self.assertEqual(ma_payload['report']['metadata']['aggregation_method'], '0.70_max_plus_0.30_mean')

        ma_map_res = self.client.get('/api/reports/map', headers=self._auth_headers(self.citizen_token))
        ma_map_pts = {p['report_id']: p for p in ma_map_res.get_json()['points']}
        self.assertAlmostEqual(ma_map_pts[ma_id]['report_rvsi'], expected_rvsi, places=2)

    def test_02_corridor_batch_frontend_render_consistency(self):
        """
        Verify frontend/js/submission.js renderBatchCompletion() reads ai_assessment
        (exact backend response shape) and renders Pothole, CRITICAL, confidence, and RVSI
        instead of falling back to LOW and blank class.
        """
        node_script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync('frontend/js/submission.js', 'utf8');
const elements = {};
function makeEl(id) {
  return {
    id,
    innerHTML: '',
    textContent: '',
    scrollIntoView() {},
    classList: { add(){}, remove(){}, toggle(){} }
  };
}
const document = {
  getElementById(id) {
    if (!elements[id]) elements[id] = makeEl(id);
    return elements[id];
  },
  querySelectorAll() { return []; }
};
const sandbox = { document, window: {}, console, Date };
vm.createContext(sandbox);
vm.runInContext(src + '\nthis.__Submission = Submission;', sandbox);

sandbox.__Submission.renderBatchCompletion({
  is_batch: true,
  batch_count: 2,
  reports: [
    {
      report_id: 'rep_1',
      display_id: 'REP-AAA111',
      location: 'Ngong Rd KM 1',
      ai_assessment: {
        defect_class: 'Pothole',
        confidence_score: 0.91,
        relative_severity: 'Critical',
        rvsi_score: 84.5
      }
    },
    {
      report_id: 'rep_2',
      display_id: 'REP-BBB222',
      location: 'Ngong Rd KM 2',
      ai_assessment: {
        defect_class: 'Crack',
        confidence_score: 0.78,
        relative_severity: 'Medium',
        rvsi_score: 48.2
      }
    }
  ]
});
console.log(elements['batchObservationsList'].innerHTML);
"""
        proc = subprocess.run(
            ['node', '-e', node_script],
            capture_output=True,
            text=True,
            check=True,
        )
        html = proc.stdout
        self.assertIn('Pothole', html)
        self.assertIn('CRITICAL', html)
        self.assertIn('91%', html)
        self.assertIn('RVSI 84.5', html)
        self.assertIn('Crack', html)
        self.assertIn('MEDIUM', html)
        self.assertNotIn('>LOW<', html)

    def test_03_rejected_engineer_notification_reapply_and_security_guards(self):
        """
        Verify complete governance recovery lifecycle:
        - Engineer registers -> pending -> 403 on Engineer routes, Citizen routes allowed.
        - Admin rejects with reason + note -> rejection_history recorded, notification sent,
          profile exposes reason/note, Engineer still blocked (403) on Engineer routes.
        - Rejected Engineer reapplies with corrected EBK -> returns to pending (NEVER auto-approved),
          rejection_history preserved, Admin notified, still 403 on Engineer routes.
        - Admin approves -> verified, rejection_history preserved, Engineer routes now 200.
        """
        reg_res = self.client.post('/api/auth/register', json={
            'name': 'Jecton Onyango',
            'email': 'jecton.demo@infravision.test',
            'password': 'StrongPassword1!',
            'role': 'engineer',
            'engineering_category': 'Professional Engineer',
            'professional_reg_no': 'A99999',
            'organization': 'Demo Civil Works',
            'phone': '+254700000001',
        })
        self.assertEqual(reg_res.status_code, 201, reg_res.get_data(as_text=True))
        eng_user = reg_res.get_json()['user']
        eng_id = eng_user['user_id']
        eng_token = reg_res.get_json()['token']
        self.assertEqual(eng_user['verification_status'], 'pending')

        # Pending engineer blocked on Engineer-only routes, allowed on Citizen report listing
        self.assertEqual(
            self.client.get('/api/reviews/reports', headers=self._auth_headers(eng_token)).status_code,
            403,
        )
        self.assertEqual(
            self.client.get('/api/analytics/summary', headers=self._auth_headers(eng_token)).status_code,
            403,
        )
        self.assertEqual(
            self.client.get('/api/reports', headers=self._auth_headers(eng_token)).status_code,
            200,
        )

        # Admin rejects with selectable reason + supplementary note
        rej_res = self.client.put(
            f'/api/admin/users/{eng_id}/verify',
            headers=self._auth_headers(self.admin_token),
            json={
                'status': 'rejected',
                'rejection_reason': 'EBK number appears incorrect',
                'rejection_notes': 'A99999 was not found in the Engineers Board of Kenya register.',
            },
        )
        self.assertEqual(rej_res.status_code, 200, rej_res.get_data(as_text=True))

        # Check notification sent to Engineer via real API
        notif_res = self.client.get('/api/users/notifications', headers=self._auth_headers(eng_token))
        self.assertEqual(notif_res.status_code, 200)
        notifs = notif_res.get_json().get('notifications', [])
        self.assertTrue(any(n.get('event_type') == 'engineer_verification_decision' for n in notifs))

        # Check profile exposes rejection reason, notes, and history
        prof_res = self.client.get('/api/auth/profile', headers=self._auth_headers(eng_token))
        self.assertEqual(prof_res.status_code, 200)
        eng_det = prof_res.get_json()['engineering_details']
        self.assertEqual(eng_det['verification_status'], 'rejected')
        self.assertEqual(eng_det['rejection_reason'], 'EBK number appears incorrect')
        self.assertIn('not found', eng_det['rejection_notes'])
        self.assertEqual(len(eng_det['rejection_history']), 1)

        # Rejected engineer MUST still be blocked (403) on Engineer routes even via direct API call
        self.assertEqual(
            self.client.get('/api/reviews/reports', headers=self._auth_headers(eng_token)).status_code,
            403,
        )
        self.assertEqual(
            self.client.get('/api/analytics/summary', headers=self._auth_headers(eng_token)).status_code,
            403,
        )

        # Rejected engineer corrects EBK details and resubmits
        reapply_res = self.client.post(
            '/api/auth/engineer/reapply',
            headers=self._auth_headers(eng_token),
            json={
                'name': 'Jecton Onyango',
                'engineering_category': 'Professional Engineer',
                'professional_reg_no': 'A4821',
                'organization': 'KeNHA Nairobi Region',
                'phone': '+254700000001',
            },
        )
        self.assertEqual(reapply_res.status_code, 200, reapply_res.get_data(as_text=True))
        reapply_data = reapply_res.get_json()
        self.assertEqual(reapply_data['user']['verification_status'], 'pending')
        self.assertEqual(reapply_data['user']['professional_reg_no'], 'A4821')

        # Confirm rejection_history is preserved and Admin received resubmission notification
        db_eng = db_service.find_one('users', {'_id': eng_id})
        self.assertEqual(len(db_eng.get('rejection_history', [])), 1)
        self.assertEqual(db_eng.get('resubmission_count'), 1)
        admin_notif_res = self.client.get('/api/users/notifications', headers=self._auth_headers(self.admin_token))
        self.assertEqual(admin_notif_res.status_code, 200)
        admin_notifs = admin_notif_res.get_json().get('notifications', [])
        self.assertTrue(any(n.get('event_type') == 'engineer_registered' for n in admin_notifs))

        # Still blocked (403) while pending re-verification (never auto-approved)
        self.assertEqual(
            self.client.get('/api/reviews/reports', headers=self._auth_headers(eng_token)).status_code,
            403,
        )

        # Admin manually approves after EBK register check
        app_res = self.client.put(
            f'/api/admin/users/{eng_id}/verify',
            headers=self._auth_headers(self.admin_token),
            json={'status': 'verified'},
        )
        self.assertEqual(app_res.status_code, 200, app_res.get_data(as_text=True))

        db_eng_after = db_service.find_one('users', {'_id': eng_id})
        self.assertEqual(db_eng_after['verification_status'], 'verified')
        self.assertEqual(len(db_eng_after.get('rejection_history', [])), 1)
        self.assertTrue(db_eng_after.get('ebk_manual_check_recorded'))

        # Now verified engineer gains access
        verified_token = self._make_token({
            'user_id': eng_id,
            'email': 'jecton.demo@infravision.test',
            'role': 'engineer',
            'name': 'Jecton Onyango',
            'verification_status': 'verified',
        })
        self.assertEqual(
            self.client.get('/api/reviews/reports', headers=self._auth_headers(verified_token)).status_code,
            200,
        )

    def test_04_ebk_uniqueness_and_format_guards(self):
        """
        Verify EBK format validation (400) and duplicate/conflicting EBK protection (409)
        across registration, reapplication, and administrative approval.
        """
        # Seed an already verified engineer holding isolated test EBK A98582
        db_service.insert('users', {
            'name': 'Existing Verified Engineer',
            'email': 'verified.eng@infravision.test',
            'password_hash': 'hashed',
            'role': 'engineer',
            'engineering_category': 'Professional Engineer',
            'professional_reg_no': 'A98582',
            'verification_status': 'verified',
            'two_factor_enabled': True,
        })

        # 1) Registering with duplicate EBK -> 409
        dup_reg = self.client.post('/api/auth/register', json={
            'name': 'Duplicate Applicant',
            'email': 'dup.applicant@infravision.test',
            'password': 'StrongPassword1!',
            'role': 'engineer',
            'engineering_category': 'Professional Engineer',
            'professional_reg_no': 'A98582',
        })
        self.assertEqual(dup_reg.status_code, 409)

        # 2) Rejected engineer attempting invalid format -> 400; duplicate EBK -> 409
        rej_id = db_service.insert('users', {
            'name': 'Rejected Applicant',
            'email': 'rej.applicant@infravision.test',
            'password_hash': 'hashed',
            'role': 'engineer',
            'engineering_category': 'Professional Engineer',
            'professional_reg_no': 'A98901',
            'verification_status': 'rejected',
            'two_factor_enabled': True,
        })
        rej_token = self._make_token({
            'user_id': str(rej_id),
            'email': 'rej.applicant@infravision.test',
            'role': 'engineer',
            'name': 'Rejected Applicant',
            'verification_status': 'rejected',
        })

        bad_fmt = self.client.post(
            '/api/auth/engineer/reapply',
            headers=self._auth_headers(rej_token),
            json={
                'name': 'Rejected Applicant',
                'engineering_category': 'Professional Engineer',
                'professional_reg_no': 'INVALID-123',
            },
        )
        self.assertEqual(bad_fmt.status_code, 400)

        conflict_reapply = self.client.post(
            '/api/auth/engineer/reapply',
            headers=self._auth_headers(rej_token),
            json={
                'name': 'Rejected Applicant',
                'engineering_category': 'Professional Engineer',
                'professional_reg_no': 'A98582',
            },
        )
        self.assertEqual(conflict_reapply.status_code, 409)

        # 3) Admin attempting to verify an account with conflicting EBK -> 409
        db_service.update_one('users', {'_id': str(rej_id)}, {'professional_reg_no': 'A98582', 'verification_status': 'pending'})
        conflict_verify = self.client.put(
            f'/api/admin/users/{rej_id}/verify',
            headers=self._auth_headers(self.admin_token),
            json={'status': 'verified'},
        )
        self.assertEqual(conflict_verify.status_code, 409)

    def test_05_next_action_recommendations_and_public_map_clarity(self):
        """
        Verify Next Action Recommendation persistence:
        - 'On-site inspection recommended' stores follow_up_date and exposes it safely on Map popup.
        - 'Refer to maintenance / responsible asset team' records recommendation without
          auto-creating external tickets or unconfirmed public roadwork/safety advisories.
        """
        eng_id = db_service.insert('users', {
            'name': 'Eng Regina',
            'email': 'regina.audit@infravision.test',
            'password_hash': 'hashed',
            'role': 'engineer',
            'engineering_category': 'Professional Engineer',
            'professional_reg_no': 'A98101',
            'verification_status': 'verified',
            'two_factor_enabled': True,
        })
        eng_token = self._make_token({
            'user_id': str(eng_id),
            'email': 'regina.audit@infravision.test',
            'role': 'engineer',
            'name': 'Eng Regina',
            'verification_status': 'verified',
        })

        rep_id = db_service.insert('infrastructure_reports', {
            'user_id': str(self.citizen_id),
            'status': 'Received',
            'date_submitted': '2026-11-27T10:00:00Z',
            'metadata': {
                'asset_type': 'Road / Pavement',
                'location_name': 'Mombasa Road',
                'latitude': -1.3300,
                'longitude': 36.8500,
                'defect_class': 'Pothole',
                'relative_severity': 'Critical',
                'report_rvsi': 81.2,
                'confidence_score': 0.89,
            },
        })

        # 1) On-site inspection recommended + target date
        rev1 = self.client.post(
            f'/api/reviews/report/{rep_id}',
            headers=self._auth_headers(eng_token),
            json={
                'target_status': 'Verified',
                'next_action': 'On-site inspection recommended',
                'follow_up_date': '2026-12-05',
                'review_notes': 'Private field crew note — do not leak publicly.',
            },
        )
        self.assertEqual(rev1.status_code, 200, rev1.get_data(as_text=True))

        map_res1 = self.client.get('/api/reports/map')
        self.assertEqual(map_res1.status_code, 200)
        pts1 = [p for p in map_res1.get_json()['points'] if p['report_id'] == str(rep_id)]
        self.assertEqual(len(pts1), 1)
        prof1 = pts1[0]['professional_assessment']
        self.assertEqual(prof1['next_action'], 'On-site inspection recommended')
        self.assertEqual(prof1['follow_up_date'], '2026-12-05')
        self.assertNotIn('Private field crew note', json.dumps(pts1[0]))

        # 2) Refer to maintenance / responsible asset team
        rev2 = self.client.post(
            f'/api/reviews/report/{rep_id}',
            headers=self._auth_headers(eng_token),
            json={
                'target_status': 'Under Review',
                'next_action': 'Refer to maintenance / responsible asset team',
                'review_notes': 'Recommend KeNHA patching team.',
            },
        )
        self.assertEqual(rev2.status_code, 200, rev2.get_data(as_text=True))

        map_res2 = self.client.get('/api/reports/map')
        pts2 = [p for p in map_res2.get_json()['points'] if p['report_id'] == str(rep_id)]
        self.assertEqual(
            pts2[0]['professional_assessment']['next_action'],
            'Refer to maintenance / responsible asset team',
        )
        # Confirm no unconfirmed public roadwork / safety advisory was auto-generated
        advisories = db_service.find('safety_advisories', {'report_id': str(rep_id)})
        self.assertEqual(len(advisories), 0)


if __name__ == '__main__':
    unittest.main()
