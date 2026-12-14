"""
给所有接口提供统一的 email 操作
"""

from __future__ import annotations
from pathlib import Path
from typing import List, Literal
from pydantic import BaseModel, RootModel, EmailStr, ConfigDict, Field
from email.message import EmailMessage
from loguru import logger
import yaml
import asyncio
import aiosmtplib 


class AttachmentFormatError(Exception):
    """附件文件格式错误"""


class EmailAddress(RootModel[EmailStr]):
    model_config = ConfigDict(frozen=True)

    # 自带 root 属性
    def __str__(self) -> str:
        return self.root

    @property
    def domain(self) -> str: 
        return self.root.split("@", maxsplit=1)[1]


class AttachmentFormat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suffix: List[str]
    maintype: str
    subtype: str


class EmailConfig(BaseModel):
    model_config = ConfigDict(extra="allow") # 允许未声明的键值对

    SMTP_SERVER : str = "smtp.qiye.163.com"
    SMTP_PORT : int = 465
    FROM : EmailAddress
    FIX_CC : List[EmailAddress] # 固定抄送人
    PASSWORD: str
    ATTACHMENT_FORMAT : List[AttachmentFormat] = Field(default_factory=list)


class EmailServer():
    def __init__(self,
        CONFIG : EmailConfig,
        TO : EmailAddress,
        EXTRA_CC : List[EmailAddress] = []
    ):
        self.config = CONFIG
        self.to = TO 
        self.extra_cc = EXTRA_CC

    def _create_cc(self):
        if self.extra_cc:
            total_cc = self.config.FIX_CC + self.extra_cc
        else:
            total_cc = self.config.FIX_CC
        return ", ".join([str(i) for i in total_cc])

    def _create_attachment_type(self, suffix):
        if supports := getattr(self.config, "ATTACHMENT_FORMAT", None):
            for support in supports:
                if suffix in support.suffix:
                    return support.maintype, support.subtype
            logger.error(f"不支持的附件格式: {suffix}")
            raise AttachmentFormatError(f"不支持的附件格式: {suffix}")
        else:
            if suffix in ["txt","html","TXT","HTML"]:
                maintype, subtype = "text", "plain"
            elif suffix in ["pdf", "PDF"]:
                maintype, subtype = "application", "pdf"
            elif suffix in ["docx", "DOCX"]:
                maintype, subtype = "application", "octet-stream"
            else:
                logger.error(f"不支持的附件格式: {suffix}")
                raise AttachmentFormatError(f"不支持的附件格式: {suffix}")
            return maintype, subtype

    def _create_message(self, 
        title: str, 
        body: str, 
        attachment: List[Path]
    ) -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = self.config.FROM.root
        msg["To"] = self.to.root
        msg["Cc"] = self._create_cc()
        msg["Subject"] = title
        msg.set_content(body)

        for afile in attachment:
            afile = Path(afile)
            suffix = afile.suffix.lstrip(".").lower()
            maintype, subtype = self._create_attachment_type(suffix)
            msg.add_attachment(
                afile.read_bytes(),
                maintype=maintype,
                subtype=subtype,
                filename=afile.name
            )
        return msg

    async def send(self, message: EmailMessage) -> Literal[0,1]:
        try:
            await aiosmtplib.send(
                message, 
                hostname = self.config.SMTP_SERVER,
                port = self.config.SMTP_PORT,
                username = self.config.FROM.root,
                password = self.config.PASSWORD,
                use_tls = True
            )
            return 1
        except Exception as err:
            logger.error(str(err))
            return 0

def load_config(cfile: str | Path) -> EmailConfig:
    with open(Path(cfile), "r", encoding="utf-8") as cf:
        config = EmailConfig(**yaml.safe_load(cf))
    

    return config
