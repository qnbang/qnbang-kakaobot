#!/usr/bin/env python3
"""카카오 투표 첨부 형식 파서의 회귀 테스트."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import kakaobot


class PollAttachmentTests(unittest.TestCase):
    def test_standard_kakao_shape(self):
        attachment = json.dumps({
            "title": "점심 메뉴",
            "os": [{"its": [{"tt": "국밥", "vc": 3}, {"tt": "샐러드", "vc": 1}]}],
        })
        self.assertEqual(
            kakaobot._parse_poll_attachment(attachment),
            ("점심 메뉴", [("국밥", 3), ("샐러드", 1)]),
        )

    def test_alternate_shape_without_counts(self):
        attachment = json.dumps({"pollTitle": "날짜", "options": ["월요일", {"text": "화요일"}]})
        self.assertEqual(
            kakaobot._parse_poll_attachment(attachment),
            ("날짜", [("월요일", None), ("화요일", None)]),
        )

    def test_invalid_attachment(self):
        self.assertEqual(kakaobot._parse_poll_attachment("not-json"), ("", []))


if __name__ == "__main__":
    unittest.main()
