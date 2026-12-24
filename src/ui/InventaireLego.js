/* Fenêtre de DSM qui affiche l'application sur la même adresse que DSM : elle fonctionne donc aussi
   par QuickConnect, qui ne donne pas accès aux autres ports. */
Ext.ns("SYNO.SDS.InventaireLego");

Ext.define("SYNO.SDS.InventaireLego.Application", {
    extend: "SYNO.SDS.AppInstance",
    appWindowName: "SYNO.SDS.InventaireLego.AppWindow",
    constructor: function () {
        this.callParent(arguments);
    }
});

Ext.define("SYNO.SDS.InventaireLego.AppWindow", {
    extend: "SYNO.SDS.AppWindow",
    constructor: function (config) {
        // Adresse différente à chaque ouverture : le navigateur ne ressort pas la page d'une ancienne version.
        var url = "/webman/3rdparty/inventaire-lego/index.html?t=" + Date.now();
        // « onload » donne le clavier à la page : le lecteur de codes-barres écrit là où est le curseur.
        this.callParent([Ext.apply({
            title: "Inventaire LEGO",
            width: 1120,
            height: 760,
            minWidth: 360,
            minHeight: 480,
            resizable: true,
            maximizable: true,
            minimizable: true,
            layout: "fit",
            items: [new Ext.Panel({
                border: false,
                layout: "fit",
                html: '<iframe title="Inventaire LEGO" allow="camera" onload="this.contentWindow.focus()" src="' + url +
                    '" style="width:100%;height:100%;border:0;display:block"></iframe>'
            })]
        }, config || {})]);
    }
});
