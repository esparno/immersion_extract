"""What the YouTube run tests share: a video's folder and report, and the fake tools."""

from helpers import FakeToolsTestCase


STEM = "Mi Historia 오늘의 이야기"


LONG_TITLE_STEMS = {
    "Podcast de Historia y Cultura. La conquista de Tenochtitlan",
    "Podcast de Historia y Cultura. El virreinato de la Nueva",
    "Podcast de Historia y Cultura. La independencia",
}


VTT = [{"ext": "vtt"}]


class SingleVideoTestCase(FakeToolsTestCase):
    def video_folder(self, video_id):
        return next(self.out.glob(f"*__{video_id}"))

    def report(self, video_id):
        return self.read_json(self.video_folder(video_id) / "Extras" / "report.json")

    def srt(self, video_id):
        return (self.video_folder(video_id) / f"{STEM}.srt").read_text(encoding="utf-8")
