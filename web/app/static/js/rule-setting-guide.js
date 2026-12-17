(function () {
    'use strict';

    const fields = {
        account: 'rule_use_bot',
        strict: 'rule_strict_hide_sender',
        sender: 'rule_show_sender',
        link: 'rule_show_link',
        template: 'rule_userinfo_template'
    };

    function element(key) {
        return document.getElementById(fields[key]);
    }

    function setText(id, value) {
        const node = document.getElementById(id);
        if (node) node.textContent = value;
    }

    function setVisible(id, visible) {
        const node = document.getElementById(id);
        if (node) node.hidden = !visible;
    }

    function update() {
        if (!element('account')) return;
        const botMode = element('account').value === 'true';
        const strictHide = element('strict').checked;
        const hideSource = strictHide;
        const addSender = element('sender').checked && !strictHide;
        const senderTemplate = element('template').value.trim();
        const author = senderTemplate
            ? senderTemplate.replaceAll('{name}', '小王').replaceAll('{id}', '123456')
            : '小王';
        setVisible('senderAccountNote', !botMode);
        setVisible('aiAccountNote', !botMode);
        setVisible('replaceAccountNote', !botMode);
        setVisible('linkSourceNote', element('link').checked && botMode);
        setText('nativeSourcePreview', hideSource
            ? '原生标记：隐藏'
            : '原生标记：转发自 来源群');
        setText('nativeBodyPreview', '正文：今天有新鞋到货');
        setText('rebuiltBodyPreview', '正文：' + (addSender && botMode ? author + ' · ' : '') + '今天有新鞋到货');
    }

    document.addEventListener('DOMContentLoaded', function () {
        const editor = document.getElementById('ruleEditorModal');
        if (!editor) return;
        editor.addEventListener('change', update);
        editor.addEventListener('input', update);
        editor.addEventListener('shown.bs.modal', update);
        update();
    });
    window.updateRuleSettingGuide = update;
}());
