"""Shared data model for a scraped TikTok video."""
from dataclasses import dataclass, field, asdict
from typing import List


@dataclass
class Video:
    id: str
    url: str
    description: str = ""
    author: str = ""
    author_followers: int = 0
    views: int = 0
    likes: int = 0
    comments: int = 0
    shares: int = 0
    saves: int = 0
    duration_sec: int = 0
    created_at: str = ""
    music_title: str = ""
    music_original: bool = False
    hashtags: List[str] = field(default_factory=list)
    transcript: str = ""
    local_path: str = ""

    @property
    def engagement_rate(self) -> float:
        """(likes + comments + shares + saves) / views — 'good reception' signal."""
        if not self.views:
            return 0.0
        return (self.likes + self.comments + self.shares + self.saves) / self.views

    def to_dict(self) -> dict:
        d = asdict(self)
        d["engagement_rate"] = round(self.engagement_rate, 5)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Video":
        d = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**d)


def composite_score(v: Video, max_views: int) -> float:
    """Rank by a blend of reach (views) and reception (engagement rate).

    Views are normalized against the best performer in the batch so a video
    with 10x fewer views but stellar engagement can still surface.
    """
    view_part = (v.views / max_views) if max_views else 0.0
    er_part = min(v.engagement_rate / 0.15, 1.0)  # 15%+ ER caps the scale
    return 0.6 * view_part + 0.4 * er_part
