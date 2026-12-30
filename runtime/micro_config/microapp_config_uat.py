# UAT 业务/SDK 配置与 SIT 一致，直接复用，避免两处漂移。
from .microapp_config_sit import app_env  # noqa: F401

microapp_config = {
    "system.code": "EUVD",
    "system.microapp.code": "EUVD-DEEPRESEARCH",
    "system.port": "8080",
    "system.env": "UAT",
    "system.microapp.type": "MICROAPP",
    "system.microapp.apiVersion": "V-1.0",
    "system.microapp.implVersion": "V-1.0",
    "jumpcloud.regcenter.serverip": "jcld-chn-slb-hf-1.bocomm.uatc",
    "jumpcloud.regcenter.port": "8094",
    "jumpcloud.confcenter.serverip": "jcld-chn-slb-hf-1.bocomm.uatc",
    "jumpcloud.confcenter.port": "8093",
    "jumpcloud.regcenter.renew.timeMills": "30",
    "jumpcloud.regcenter.renew.retry": "5",
    "jumpcloud.confcenter.configVersion": "V-UAT",
    "jumpcloud.regcenter.renew.noRegistry.enabled": "false",
    "logger.level": "INFO"
}
