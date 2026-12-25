import configparser
import logging
from pathlib import Path

from exceptions import ConfigError


def load_settings(path='config.cfg'):
    # 相对路径按“本文件所在目录”解析：这样从任意工作目录运行 python core.py 都能找到配置。
    # 传绝对路径时保持原样。
    cfg_path = Path(path)
    if not cfg_path.is_absolute():
        cfg_path = Path(__file__).resolve().parent / cfg_path

    # === 原始实现（保留备查）：用 FileExistsError 表达“文件不存在”，异常类型语义是反的；
    # 而且 path 是相对当前工作目录的，从别的目录运行会误报不存在 ===
    # if not os.path.exists(path):
    #     raise FileExistsError(f'配置文件{path}不存在')
    # === 修改后：语义正确，并且报出绝对路径，方便定位 ===
    if not cfg_path.is_file():
        raise ConfigError(f'配置文件不存在：{cfg_path}')

    cfg = configparser.ConfigParser()
    try:
        read_files = cfg.read(cfg_path, encoding='utf-8')
    except (configparser.Error, UnicodeDecodeError) as exc:
        raise ConfigError(f'配置文件格式错误：{cfg_path}（{exc}）') from exc
    except OSError as exc:
        raise ConfigError(f'配置文件读取失败：{cfg_path}（{exc}）') from exc

    if not read_files:
        raise ConfigError(f'配置文件读取为空：{cfg_path}')

    # === 原始实现（保留备查）：用一个 try/except Exception 把所有问题都压成 KeyError('必填内容存在空值')，
    # 分不清是“缺字段”还是“类型写错”，而且 email / password 不在 try 里，缺 key 时直接裸 KeyError ===
    # try:
    #     user_auth_token = cfg['account']['user_auth_token']
    #     format_id = cfg.getint('download', 'format_id')
    #     path = cfg['download']['path']
    #     min_interval = cfg.getint('download', 'min_interval')
    # except Exception:
    #     logging.error('必填内容读取失败，请重新填写', exc_info=True)
    #     raise KeyError('必填内容存在空值')
    # === 修改后：先统一检查“字段是否存在”，再检查“值是否合法”，报错指出具体字段 ===
    required_fields = [
        ('account', 'user_auth_token'),
        ('download', 'path'),
        ('download', 'format_id'),
        ('download', 'min_interval'),
    ]
    missing = [f'{section}.{option}' for section, option in required_fields
               if not cfg.has_option(section, option)]
    if missing:
        raise ConfigError(f'config.cfg 缺少必填字段：{"、".join(missing)}（请参考 README 的配置说明）')

    try:
        user_auth_token = cfg.get('account', 'user_auth_token').strip()
        download_path = cfg.get('download', 'path').strip()
        format_id = cfg.getint('download', 'format_id')
        min_interval = cfg.getint('download', 'min_interval')
    except (configparser.Error, ValueError) as exc:
        raise ConfigError(
            f'config.cfg 字段类型错误：download.format_id / download.min_interval 必须是整数（{exc}）'
        ) from exc

    # 处理必填字段
    if not user_auth_token:
        raise ConfigError('config.cfg 必填字段为空：account.user_auth_token')
    if not download_path:
        raise ConfigError('config.cfg 必填字段为空：download.path')
    if format_id <= 0:
        raise ConfigError(f'config.cfg 字段非法：download.format_id={format_id}（常见取值 5 / 6 / 7 / 27）')
    if min_interval < 0:
        raise ConfigError(f'config.cfg 字段非法：download.min_interval={min_interval}（不能为负数）')

    logging.debug('配置文件读取成功：%s', cfg_path)

    return {
        # 原始写法 cfg['account']['email'] 在字段缺失时会抛 KeyError，这里改成可缺省
        'email': cfg['account'].get('email', '').strip(),
        'password': cfg['account'].get('password', '').strip(),
        'path': download_path,
        'format_id': format_id,
        'min_interval': min_interval,
        'mongodb_address': cfg['account'].get('mongodb_address', '').strip() or None,
        'user_auth_token': user_auth_token,
        'another_user_auth_token': cfg['account'].get('another_user_auth_token', '').strip(),
        'app_id': cfg['account'].get('app_id', '').strip(),
        'secrets': cfg['account'].get('secrets', '').strip(),
    }


def main():
    try:
        result = load_settings()
    except ConfigError as exc:
        logging.error('%s', exc)
        return 1
    print(result)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
