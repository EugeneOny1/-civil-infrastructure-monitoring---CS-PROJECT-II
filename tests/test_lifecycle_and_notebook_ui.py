import os
import re
import unittest


ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))


class TestLifecycleDisplayAndNotebookUI(unittest.TestCase):
    """Focused regression tests for P0 lifecycle order, Inspection Notebook, Map popups, report identity, coordinates, and mobile responsiveness."""

    def _read(self, *rel_parts):
        path = os.path.join(ROOT_DIR, *rel_parts)
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()

    def test_citizen_report_lifecycle_order_is_canonical(self):
        content = self._read('frontend', 'js', 'app.js')

        self.assertIn("const stages = ['Received', 'Verified', 'Under Review', 'Resolved'];", content)
        self.assertNotIn("const stages = ['Received', 'Under Review', 'Verified', 'Resolved'];", content)

        pos_received = content.find('<span class="tracking-step-title">1. Received</span>')
        pos_verified = content.find('<span class="tracking-step-title">2. Verified</span>')
        pos_under_review = content.find('<span class="tracking-step-title">3. Under Review</span>')
        pos_resolved = content.find('<span class="tracking-step-title">4. Resolved</span>')

        self.assertGreater(pos_received, -1)
        self.assertGreater(pos_verified, pos_received)
        self.assertGreater(pos_under_review, pos_verified)
        self.assertGreater(pos_resolved, pos_under_review)

        self.assertNotIn('2. Under Review', content)
        self.assertNotIn('3. Verified', content)

    def test_inspection_notebook_portals_to_body_and_resets_scroll(self):
        content = self._read('frontend', 'js', 'review.js')

        self.assertIn('document.body.appendChild(drawerOverlay);', content)
        self.assertIn("document.body.classList.add('notebook-drawer-open');", content)
        self.assertIn("document.body.classList.remove('notebook-drawer-open');", content)
        self.assertIn('drawerBody.scrollTop = 0;', content)
        self.assertIn('preventScroll: true', content)

    def test_inspection_notebook_css_supports_viewport_height_and_inner_scroll(self):
        css = self._read('frontend', 'css', 'main.css')

        self.assertIn('body.notebook-drawer-open', css)
        self.assertRegex(css, r'\.notebook-drawer-overlay\s*\{[^}]*height:\s*100dvh;', re.DOTALL)
        self.assertRegex(css, r'\.notebook-drawer-body\s*\{[^}]*min-height:\s*0;', re.DOTALL)

    def test_mobile_map_popup_persistence_and_scroll_guards(self):
        map_js = self._read('frontend', 'js', 'map.js')
        main_css = self._read('frontend', 'css', 'main.css')

        self.assertIn("this.map.on('popupopen'", map_js)
        self.assertIn('L.DomEvent.disableClickPropagation(popupEl);', map_js)
        self.assertIn('L.DomEvent.disableScrollPropagation(popupEl);', map_js)
        self.assertIn('this.map.invalidateSize({ pan: false });', map_js)
        self.assertIn('.leaflet-custom-popup .leaflet-popup-content', main_css)
        self.assertIn('touch-action: pan-y;', main_css)

    def test_report_identity_and_async_race_guards(self):
        app_js = self._read('frontend', 'js', 'app.js')
        review_js = self._read('frontend', 'js', 'review.js')

        self.assertIn("this.navigateTo('view-review', { reportId });", app_js)
        self.assertNotIn("this.navigateTo('view-review', reportId);", app_js)
        self.assertIn("typeof params === 'string' ? params : params?.reportId", app_js)

        self.assertIn('this._activeReportLoadToken = (this._activeReportLoadToken || 0) + 1;', review_js)
        self.assertIn('if (loadToken !== this._activeReportLoadToken) return;', review_js)
        self.assertIn('extractReportCoordinates(report, asset = null)', review_js)
        self.assertNotIn("!this.caseworkReports.some(r => (r.report_id || r._id) === targetId)", review_js)
        self.assertIn("stageVerified.classList.toggle('hidden', !isVerified);", review_js)
        self.assertIn("stageUnderReview.classList.toggle('hidden', !isUnderReview);", review_js)

    def test_mandatory_coordinate_validation_for_new_submissions(self):
        sub_js = self._read('frontend', 'js', 'submission.js')

        self.assertIn('const isValidCoordPair = (coords) =>', sub_js)
        self.assertIn("activeRelChoice === 'multi_defect'", sub_js)
        self.assertIn("Please tag the exact geographic location on the map using 'Tag Location' before submitting.", sub_js)

    def test_mobile_responsive_overflow_guards_no_blind_body_clip(self):
        comp_css = self._read('frontend', 'css', 'components.css')
        main_css = self._read('frontend', 'css', 'main.css')

        self.assertIn('minmax(min(100%, 320px), 1fr)', comp_css)
        self.assertIn('minmax(min(100%, 280px), 1fr)', main_css)
        self.assertIn('#adminCorrectionsTable', comp_css)
        self.assertIn('#adminUsersTable', comp_css)
        self.assertIn('.tracking-stepper', comp_css)

    def test_backend_canonical_lifecycle_transitions_preserved(self):
        content = self._read('backend', 'app', 'models', 'report.py')

        self.assertIn('STATUS_RECEIVED: [STATUS_VERIFIED]', content)
        self.assertIn('STATUS_VERIFIED: [STATUS_UNDER_REVIEW]', content)
        self.assertIn('STATUS_UNDER_REVIEW: [STATUS_RESOLVED]', content)


if __name__ == '__main__':
    unittest.main()
