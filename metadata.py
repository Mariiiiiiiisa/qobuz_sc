import os

import logging
import requests
from mutagen import MutagenError
from mutagen.flac import FLAC, Picture
from mutagen.id3 import ID3, ID3NoHeaderError
import mutagen.id3 as id3

from settings import load_settings

from exceptions import MetadataError

# 封面下载超时（秒）：(连接超时, 读取超时)。原 MP3 分支连超时都没有
_COVER_TIMEOUT = (10, 60)


def to_text(value):
    """把元数据字段安全地转成字符串。

    原代码直接 audio["TITLE"] = track_data.get('track_title')，
    值为 None 时 mutagen 会写成字符串 "None"，播放器里就能看到一首叫 None 的歌。
    """
    return '' if value is None else str(value).strip()


def fetch_cover(image_url):
    """下载封面并返回 (二进制内容, mime)。

    封面属于锦上添花：下载失败只告警、不抛异常，否则一首歌的其他标签也全丢。
    """
    if not image_url:
        logging.warning('没有封面地址，跳过封面写入')
        return None
    try:
        response = requests.get(image_url, timeout=_COVER_TIMEOUT)
        response.raise_for_status()
    except requests.exceptions.RequestException as exc:
        logging.warning('封面下载失败，跳过封面：%s', exc)
        return None

    if not response.content:
        logging.warning('封面内容为空，跳过封面')
        return None
    # 原代码把 mime 硬编码成 image/jpeg，遇到 PNG 封面会写成错误的类型
    mime = 'image/png' if response.content[:8].startswith(b'\x89PNG') else 'image/jpeg'
    return response.content, mime


def tag_flac(track_data, track_path):
    logging.info('开始为flac文件添加元数据')
    # === 原始实现（保留备查）：文件不完整/不是 FLAC 时，mutagen 抛的是裸异常，
    # 调用方无法区分“下载坏了”还是“标签写错了” ===
    # audio = FLAC(track_path)
    # === 修改后 ===
    try:
        audio = FLAC(track_path)
    except (MutagenError, OSError) as exc:
        raise MetadataError(f'无法读取 FLAC 文件（可能下载不完整）：{track_path}（{exc}）') from exc

    # === 原始实现（保留备查）：值为 None 时会写成 "None"，且封面下载失败会让整首歌失败 ===
    # audio["TITLE"] = track_data.get('track_title')
    # audio['ARTIST'] = track_data.get('performer')
    # audio['ALBUM'] = track_data.get('album_title')
    # audio['TRACKNUMBER'] = str(track_data.get('track_number'))
    # audio['COPYRIGHT'] = track_data.get('copyright')
    # === 修改后：空值不写入 ===
    for key, value in (
        ('TITLE', track_data.get('track_title')),
        ('ARTIST', track_data.get('performer')),
        ('ALBUM', track_data.get('album_title')),
        ('TRACKNUMBER', track_data.get('track_number')),
        ('COPYRIGHT', track_data.get('copyright')),
        ('DATE', track_data.get('date')),
        ('GENRE', track_data.get('genre'))
    ):
        text = to_text(value)
        if text:
            audio[key] = text

    # 嵌入封面
    cover = fetch_cover(track_data.get('cover'))
    if cover:
        picture = Picture()
        picture.type = 3
        picture.desc = 'Cover'
        picture.data, picture.mime = cover
        try:
            audio.add_picture(picture)
        except (MutagenError, ValueError) as exc:
            raise MetadataError(f'写入 FLAC 封面失败：{track_path}（{exc}）') from exc

    try:
        audio.save()
    except (MutagenError, OSError) as exc:
        raise MetadataError(f'保存 FLAC 标签失败：{track_path}（{exc}）') from exc


def tag_mp3(track_data, track_path):
    logging.info('开始为mp3文件添加元数据')
    # === 原始实现（保留备查）：只处理了“没有 ID3 头”这一种情况，
    # 文件损坏 / 权限不足抛出的异常会直接冒到顶层 ===
    # try:
    #     audio = ID3(track_path)
    # except ID3NoHeaderError:
    #     audio = ID3()
    # === 修改后 ===
    try:
        audio = ID3(track_path)
    except ID3NoHeaderError:
        # 没有 ID3 头是正常情况，新建一个空标签即可
        audio = ID3()
    except (MutagenError, OSError) as exc:
        raise MetadataError(f'无法读取/创建 MP3 标签：{track_path}（{exc}）') from exc

    # === 原始实现（保留备查）：performer 为 None 时 TPE1 会拿到空值，部分播放器显示异常 ===
    # audio["TIT2"] = id3.TIT2(encoding=3, text=track_data['track_title'])  # 标题
    # audio["TPE1"] = id3.TPE1(encoding=3, text=track_data['performer'])  # 艺术家
    # audio["TALB"] = id3.TALB(encoding=3, text=track_data['album_title'])  # 专辑
    # === 修改后 ===
    title = to_text(track_data.get('track_title'))
    performer = to_text(track_data.get('performer'))
    album = to_text(track_data.get('album_title'))
    if title:
        audio["TIT2"] = id3.TIT2(encoding=3, text=title)  # 标题
    if performer:
        audio["TPE1"] = id3.TPE1(encoding=3, text=performer)  # 艺术家
    if album:
        audio["TALB"] = id3.TALB(encoding=3, text=album)  # 专辑

    cover = fetch_cover(track_data.get('cover'))
    if cover:
        data, mime = cover
        audio["APIC"] = id3.APIC(encoding=3, mime=mime, type=3, desc="", data=data)

    try:
        audio.save(track_path, v2_version=3)
    except (MutagenError, OSError) as exc:
        raise MetadataError(f'保存 MP3 标签失败：{track_path}（{exc}）') from exc
