import sys
import sqlite3
import math

from PyQt5.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QComboBox,
    QTableWidget,
    QTableWidgetItem,
    QCheckBox,
    QProgressBar,
    QLineEdit,
    QHeaderView,
    QListWidget,
    QAbstractItemView,
    QMessageBox,
)


DB = "core/database/produtores.db"
from PyQt5.QtCore import QThread, pyqtSignal

import os

print("Banco:", os.path.abspath(DB))
print("Existe:", os.path.exists(DB))

class PesquisaWorker(QThread):

    concluido = pyqtSignal(list, int)
    progresso = pyqtSignal(int)
    erro = pyqtSignal(str)

    def __init__(self, db, sql, sql_count, params):
        super().__init__()
        self.registros_por_pagina = 1000
        self.db = db
        self.sql = sql
        self.sql_count = sql_count
        self.params = params

    def run(self):

        try:
            conn = sqlite3.connect(self.db)
            cur = conn.cursor()

            # total REAL
            cur.execute(self.sql_count, self.params)
            total = cur.fetchone()[0]

            # query principal
            cur.execute(self.sql, self.params)

            dados = []
            i = 0
            batch = 50

            while True:
                row = cur.fetchone()
                if not row:
                    break

                dados.append(row)
                i += 1

                # progresso REAL baseado no total da consulta
                if total > 0 and i % batch == 0:
                    progresso = int((i / total) * 100)
                    self.progresso.emit(progresso)

                self.msleep(1)

            conn.close()

            self.concluido.emit(dados, total)

        except Exception as e:
            self.erro.emit(str(e))


class Janela(QWidget):

    def __init__(self):
        super().__init__()
        self.pagina = 1
        self.registros_por_pagina = 1000
        self.total_paginas = 1

        self.setWindowTitle("FabioConnect CRM — Prospecção, relacionamento e comunicação comercial")
        self.resize(1200, 700)

        self.criar_tela()

        self.carregar_municipios()
        self.carregar_cnaes()
        self.pesquisar()


    def criar_tela(self):

        layout = QVBoxLayout()

        filtros = QHBoxLayout()

        self.progress = QProgressBar()

        self.progress.setRange(0, 100)
        self.progress.setValue(0)

        self.progress.hide()

        layout.addWidget(self.progress)



        filtros.addWidget(QLabel("Ordenar por"))
        self.cmb_ordenacao = QComboBox()

        self.cmb_ordenacao.addItems([
            "Município",
            "CNAE",
            "Telefone",
            "Email"
        ])
        filtros.addWidget(self.cmb_ordenacao)
        self.btn_limpar_filtros = QPushButton("Limpar filtros")
        self.btn_limpar_filtros.clicked.connect(self.limpar_tudo)
        filtros.addWidget(self.btn_limpar_filtros)




        filtros.addWidget(QLabel("Município"))
        self.txt_busca_municipio = QLineEdit()
        self.txt_busca_municipio.setPlaceholderText("Buscar município...")
        self.txt_busca_municipio.textChanged.connect(self.filtrar_municipios)



        filtros.addWidget(self.txt_busca_municipio)

        self.lst_municipios = QListWidget()

        self.lst_municipios.setSelectionMode(
            QAbstractItemView.MultiSelection
        )

        self.lst_municipios.setMaximumHeight(120)

        filtros.addWidget(self.lst_municipios)
        

        filtros.addWidget(QLabel("CNAE"))

        self.txt_busca_cnae = QLineEdit()
        self.txt_busca_cnae.setPlaceholderText("Buscar município...")
        self.txt_busca_cnae.textChanged.connect(self.filtrar_cnaes)
        filtros.addWidget(self.txt_busca_cnae)
        self.lst_cnaes = QListWidget()

        self.lst_cnaes.setSelectionMode(
            QAbstractItemView.MultiSelection
        )

        self.lst_cnaes.setMaximumHeight(120)

        filtros.addWidget(self.lst_cnaes)


        self.chk_tel = QCheckBox("Somente telefone")
        filtros.addWidget(self.chk_tel)

        self.chk_email = QCheckBox("Somente e-mail")
        filtros.addWidget(self.chk_email)

        self.btn_buscar = QPushButton("Pesquisar")
        self.btn_buscar.clicked.connect(

            self.nova_pesquisa

        )
        filtros.addWidget(self.btn_buscar)

        layout.addLayout(filtros)

        self.lbl_total = QLabel("0 registros encontrados")
        layout.addWidget(self.lbl_total)
        
        self.tabela = QTableWidget()

        self.tabela.setColumnCount(7)
        self.tabela.setColumnCount(7)
        self.tabela.setHorizontalHeaderLabels([
            "CNPJ",
            "Município",
            "CNAE",
            "Telefone",
            "Email",
            "Bairro",
            "UF"
        ])
        self.tabela.setSortingEnabled(True)

        self.tabela.horizontalHeader().setSectionResizeMode(
            QHeaderView.Stretch
        )

        layout.addWidget(self.tabela)

        self.setLayout(layout)
        nav = QHBoxLayout()

        self.btn_anterior = QPushButton("◀ Anterior")
        self.btn_proxima = QPushButton("Próxima ▶")



        self.lbl_pagina = QLabel("Página 1 de 1")
        self.btn_anterior.clicked.connect(self.pagina_anterior)
        self.btn_proxima.clicked.connect(self.proxima_pagina)

        nav.addWidget(self.btn_anterior)
        nav.addWidget(self.lbl_pagina)
        nav.addWidget(self.btn_proxima)

        layout.addLayout(nav)
    def limpar_tudo(self):
        self.limpar_municipios()
        self.limpar_cnaes()


    def filtrar_municipios(self, texto):
    
        for i in range(self.lst_municipios.count()):
            item = self.lst_municipios.item(i)
            item.setHidden(texto.lower() not in item.text().lower())

    def filtrar_cnaes(self, texto):
    
        for i in range(self.lst_cnaes.count()):
            item = self.lst_cnaes.item(i)
            item.setHidden(texto.lower() not in item.text().lower())

    def limpar_municipios(self):

        # limpa busca visual
        self.txt_busca_municipio.clear()

        # limpa seleção REAL (isso é o que faltava)
        self.lst_municipios.clearSelection()

        # mostra tudo novamente
        for i in range(self.lst_municipios.count()):
            self.lst_municipios.item(i).setHidden(False)

    def limpar_cnaes(self):

        self.txt_busca_cnae.clear()
        self.lst_cnaes.clearSelection()

        for i in range(self.lst_cnaes.count()):
            self.lst_cnaes.item(i).setHidden(False)





    def closeEvent(self, event):
        event.accept()

    def pagina_anterior(self):

        if self.pagina > 1:
            self.pagina -= 1
            self.pesquisar()

    def carregar_municipios(self):

        conn = sqlite3.connect(DB)
        cur = conn.cursor()

        cur.execute("""
            SELECT nome
            FROM municipios
            ORDER BY nome
        """)

        for row in cur.fetchall():
            self.lst_municipios.addItem(row[0])

        conn.close()

    def carregar_cnaes(self):

        conn = sqlite3.connect(DB)
        cur = conn.cursor()

        cur.execute("""
            SELECT nome
            FROM cnaes
            ORDER BY nome
        """)

        for row in cur.fetchall():
            self.lst_cnaes.addItem(row[0])

        conn.close()

    def nova_pesquisa(self):

        self.pagina = 1

        self.pesquisar()


    def proxima_pagina(self):

        if self.pagina < self.total_paginas:
            self.pagina += 1
            self.pesquisar()

    def on_resultado(self, dados, total):

        print("ON_RESULTADO CHAMADO")
        print("Recebidos:", len(dados))
        print("TOTAL:", total)

        if dados:
            print("Primeiro registro:", dados[0])

        # 🔴 finalizar progress bar
        self.progress.hide()
        self.btn_buscar.setEnabled(True)

        # 📊 total de registros
        self.total_paginas = max(1, math.ceil(total / self.registros_por_pagina))

        self.lbl_total.setText(
            f"{total:,} registros | Página {self.pagina} de {self.total_paginas}"
        )


        # 📄 cálculo de páginas
        self.total_paginas = max(
            1,
            math.ceil(total / self.registros_por_pagina)
        )

        # 📌 garante página válida
        if self.pagina > self.total_paginas:
            self.pagina = self.total_paginas

        # 🧾 atualiza label da página
        self.lbl_pagina.setText(
            f"Página {self.pagina} de {self.total_paginas}"
        )
        self.lbl_pagina.repaint()

        # 🔘 controla botões de navegação
        self.btn_anterior.setEnabled(self.pagina > 1)
        self.btn_proxima.setEnabled(self.pagina < self.total_paginas)

        # 🧹 atualiza tabela
        self.tabela.setSortingEnabled(False)
        self.tabela.clearContents()
        self.tabela.setRowCount(len(dados))

        for linha, registro in enumerate(dados):
            for coluna, valor in enumerate(registro):
                self.tabela.setItem(
                    linha,
                    coluna,
                    QTableWidgetItem("" if valor is None else str(valor))
                )

        self.tabela.setSortingEnabled(True)
        self.tabela.resizeRowsToContents()
        self.tabela.viewport().update()
        self.total_paginas = max(1, math.ceil(total / self.registros_por_pagina))
        
        self.btn_anterior.setEnabled(self.pagina > 1)
        self.btn_proxima.setEnabled(self.pagina < self.total_paginas)


        # 🔍 debug
        print("Rows tabela:", self.tabela.rowCount())
        if self.tabela.rowCount() > 0:
            print("Primeiro item:", self.tabela.item(0, 0).text())
        else:
            print("Tabela vazia")

    def on_erro(self, msg):
        self.progress.hide()
        self.btn_buscar.setEnabled(True)

        QMessageBox.critical(self, "Erro", msg)

    def pesquisar(self):

        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFormat("%p%")
        self.progress.show()

        self.btn_buscar.setEnabled(False)

        municipios = [i.text() for i in self.lst_municipios.selectedItems()]
        cnaes = [i.text() for i in self.lst_cnaes.selectedItems()]


        ordenacao = self.cmb_ordenacao.currentText()

        sql_count = """
            SELECT COUNT(*)
            FROM estabelecimentos e
            JOIN municipios m ON e.id_cidade = m.id
            JOIN cnaes c ON e.cnae = c.id
            WHERE 1=1
        """

        sql = """
            SELECT
                e.cnpj, m.nome, c.nome,
                e.telefone, e.email, e.bairro, e.uf
            FROM estabelecimentos e
            JOIN municipios m ON e.id_cidade = m.id
            JOIN cnaes c ON e.cnae = c.id
            WHERE 1=1
        """

        params = []

        # filtros
        if municipios:
            placeholders = ",".join(["?"] * len(municipios))
            sql += f" AND m.nome IN ({placeholders})"
            sql_count += f" AND m.nome IN ({placeholders})"
            params.extend(municipios)

        if cnaes:
            placeholders = ",".join(["?"] * len(cnaes))
            sql += f" AND c.nome IN ({placeholders})"
            sql_count += f" AND c.nome IN ({placeholders})"
            params.extend(cnaes)



        ordens = {
            "Município": "m.nome",
            "CNAE": "c.nome",
            "Telefone": "e.telefone",
            "Email": "e.email"
        }

        sql += f" ORDER BY {ordens.get(ordenacao, 'm.nome')}"

        # 🔥 COUNT REAL (IMPORTANTE)
        conn = sqlite3.connect(DB)
        cur = conn.cursor()
        cur.execute(sql_count, params)
        total = cur.fetchone()[0]
        conn.close()

        # 🔥 PAGINAÇÃO REAL
        offset = (self.pagina - 1) * self.registros_por_pagina
        sql += f" LIMIT {self.registros_por_pagina} OFFSET {offset}"

        print(sql)
        print(params)
        self.worker = PesquisaWorker(
            DB,
            sql,
            sql_count,
            params
        )

        self.worker.registros_por_pagina = self.registros_por_pagina
        self.worker.pagina = self.pagina

        self.worker.concluido.connect(self.on_resultado)
        self.worker.erro.connect(self.on_erro)
        self.worker.progresso.connect(self.progress.setValue)

        # 🔥 PASSA TOTAL CORRETO PRO UI
        self.worker.start()

app = QApplication(sys.argv)

janela = Janela()
janela.show()

sys.exit(app.exec_())
