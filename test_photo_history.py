from unittest import TestCase

from PIL import Image, ImageOps

from photo_history import side_by_side


class PhotoHistoryTests(TestCase):
    def test_side_by_side_requires_distinct_dates_and_appearances(self):
        photo = Image.linear_gradient('L').rotate(90).convert('RGB')
        changed = ImageOps.invert(photo)
        early, late = '2023-02-01', '2024-02-01'
        self.assertIsNone(side_by_side([(photo, early), (photo, late)]))
        self.assertIsNone(side_by_side([(changed, early), (photo, early)]))
        self.assertIsNone(side_by_side([(changed, late), (photo, None)]))
        image, caption = side_by_side([(changed, late), (photo, early)])
        self.assertEqual(image.size, (960, 400))
        self.assertIn(f'{early} e {late}', caption)
