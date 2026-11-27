from pydantic import BaseModel, ConfigDict, Field, field_validator


class DispatchPublish(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    caps: dict[str, int] = Field(default_factory=dict, max_length=20)

    @field_validator('caps')
    @classmethod
    def positive_caps(cls, value):
        for owner, cap in value.items():
            if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
                raise ValueError(f'工位 {owner} 的复测名额须为正整数')
        return value


class LateSupplement(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    rows: list[dict] = Field(min_length=1, max_length=1000)
    note: str | None = Field(default=None, max_length=1000)
