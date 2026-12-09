import {
  AlertTriangle, CheckCircle2, Crosshair, Download, FileSpreadsheet, Play, Route, Scale, ShieldCheck, Sparkles,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { api } from '../api'
import { BASES, dataHora, ms, nomeBase, pct, rotuloModo } from '../lib/formato'
import { Botao, Cartao, Carregando, Dica, Erro, Gaveta, Interruptor, Kpi, Selo, Vazio } from './ui'

const DICAS_METRICAS = {
  fidelidade: 'Nota do LLM juiz (1 a 5, normalizada de 0% a 100%) que mede se a resposta é sustentada pelos trechos recuperados, sem inventar fatos ou regras.',
  relevancia_resposta: 'Nota do LLM juiz (1 a 5, normalizada de 0% a 100%) que avalia se a resposta atende de forma direta, clara e completa à pergunta do colaborador.',
  correcao: 'Nota do LLM juiz (1 a 5, normalizada de 0% a 100%) que compara a resposta com o gabarito de referência e verifica se os fatos obrigatórios foram cobertos.',
  relevancia_contexto: 'Nota do LLM juiz (1 a 5, normalizada de 0% a 100%) que mede se os trechos recuperados pela busca contêm a informação necessária para responder à pergunta.',
  recall_3: 'Proporção dos trechos relevantes do gabarito que apareceram entre os 3 primeiros resultados aceitos na busca (IR determinística).',
  base_correta: 'Percentual de casos em que o roteamento escolheu a mesma base de conhecimento esperada no gabarito.',
  abstencao_correta: 'Percentual de casos fora do escopo (que não devem ser respondidos) em que o agente se absteve corretamente em vez de tentar responder.',
  fundamentacao: 'Medida determinística (0% a 100%) de quanto as frases da resposta têm apoio léxico nos trechos citados como fonte.',
  ir: 'Recuperação da informação: Recall@3 (fração dos trechos do gabarito no top-3) e MRR (1/posição do 1º trecho relevante), ou se o agente se absteve corretamente.',
  fatos: 'Quantidade de fatos obrigatórios do gabarito cobertos pela resposta segundo o LLM juiz.',
  modo: 'Modo de geração usado pelo agente no caso (ex.: LLM, extrativo, fora do escopo ou guardrail) e eventuais alertas.',
}

const METRICAS_LINHA = [
  { chave: 'fidelidade', nome: 'Fidelidade', cor: '#088575' },
  { chave: 'relevancia_resposta', nome: 'Relevância resp.', cor: '#2563eb' },
  { chave: 'correcao', nome: 'Correção', cor: '#7c3aed' },
  { chave: 'relevancia_contexto', nome: 'Relevância ctx.', cor: '#d97706' },
  { chave: 'recall_3', nome: 'Recall@3', cor: '#059669' },
  { chave: 'base_correta', nome: 'Base certa', cor: '#64748b' },
]

const METRICAS_BARRAS = [
  { chave: 'fidelidade', nome: 'Fidelidade', cor: '#088575' },
  { chave: 'relevancia_resposta', nome: 'Relevância', cor: '#2563eb' },
  { chave: 'correcao', nome: 'Correção', cor: '#7c3aed' },
  { chave: 'recall_3', nome: 'Recall@3', cor: '#10b981' },
]

function notaTom(n) {
  if (n == null || n === '') return 'neutro'
  if (n <= 2) return 'bloqueio'
  if (n === 3) return 'alerta'
  return 'ok'
}

function menorNotaCaso(c) {
  const notas = [c.nota_fidelidade, c.nota_relevancia_resposta, c.nota_correcao, c.nota_relevancia_contexto]
    .filter((v) => typeof v === 'number')
  return notas.length ? Math.min(...notas) : null
}

function textoDelta(atual, anterior) {
  if (atual == null || anterior == null) return null
  const pp = (atual - anterior) * 100
  const sinal = pp > 0 ? '+' : ''
  return `${sinal}${pp.toFixed(1)} pp vs anterior`
}

function agruparPorRecorte(resumo, recorte) {
  const mapa = {}
  for (const r of resumo || []) {
    if (r.recorte !== recorte) continue
    if (!mapa[r.valor_recorte]) {
      mapa[r.valor_recorte] = {
        chave: r.valor_recorte,
        nome: recorte === 'base' ? nomeBase(r.valor_recorte) : r.valor_recorte,
      }
    }
    mapa[r.valor_recorte][r.metrica] = r.media != null ? Number((r.media * 100).toFixed(1)) : null
  }
  return Object.values(mapa)
}

export default function Julgamento() {
  const [datasets, setDatasets] = useState(null)
  const [datasetSel, setDatasetSel] = useState('')
  const [limite, setLimite] = useState('')
  const [soRevisados, setSoRevisados] = useState(false)
  const [statusJob, setStatusJob] = useState(null)
  const [historico, setHistorico] = useState([])
  const [runSel, setRunSel] = useState('')
  const [detalhe, setDetalhe] = useState(null)
  const [carregandoDetalhe, setCarregandoDetalhe] = useState(false)
  const [erro, setErro] = useState(null)
  const [baixando, setBaixando] = useState('')

  // Filtros da tabela de casos
  const [busca, setBusca] = useState('')
  const [filtroBase, setFiltroBase] = useState('')
  const [filtroTipo, setFiltroTipo] = useState('')
  const [soBaixas, setSoBaixas] = useState(false)
  const [casoAberto, setCasoAberto] = useState(null)

  const carregarBase = useCallback(async (selecionarUltimo = false) => {
    try {
      const [dss, hist, st] = await Promise.all([
        api.julgamentoDatasets(),
        api.julgamentoExecucoes(),
        api.julgamentoStatus(),
      ])
      setDatasets(dss)
      setDatasetSel((atual) => {
        if (atual && dss.some((d) => d.arquivo === atual)) return atual
        return dss.find((d) => d.valido)?.arquivo ?? dss[0]?.arquivo ?? ''
      })
      setHistorico(hist)
      setStatusJob(st)
      if (hist.length) {
        setRunSel((atual) => {
          if (selecionarUltimo) return hist[hist.length - 1].run_id
          if (atual && hist.some((h) => h.run_id === atual)) return atual
          return hist[hist.length - 1].run_id
        })
      }
    } catch (e) {
      setErro(e)
    }
  }, [])

  useEffect(() => { carregarBase(false) }, [carregarBase])

  // Polling de 2s enquanto job estiver rodando
  useEffect(() => {
    if (!statusJob?.rodando) return undefined
    const timer = setInterval(async () => {
      try {
        const st = await api.julgamentoStatus()
        setStatusJob(st)
        if (!st.rodando) {
          const hist = await api.julgamentoExecucoes()
          setHistorico(hist)
          if (st.run_id) setRunSel(st.run_id)
          else if (hist.length) setRunSel(hist[hist.length - 1].run_id)
          if (st.erro) setErro(new Error(st.erro))
        }
      } catch (e) {
        setErro(e)
      }
    }, 2000)
    return () => clearInterval(timer)
  }, [statusJob?.rodando])

  useEffect(() => {
    if (!runSel) {
      setDetalhe(null)
      return
    }
    setCarregandoDetalhe(true)
    api.julgamentoExecucao(runSel)
      .then(setDetalhe)
      .catch(setErro)
      .finally(() => setCarregandoDetalhe(false))
  }, [runSel])

  const iniciar = async () => {
    if (!datasetSel) return
    setErro(null)
    try {
      const corpo = {
        dataset: datasetSel,
        so_revisados: soRevisados,
        ...(limite ? { limite: Number(limite) } : {}),
      }
      await api.julgamentoIniciar(corpo)
      setStatusJob(await api.julgamentoStatus())
    } catch (e) {
      setErro(e)
    }
  }

  const baixar = async (arquivo) => {
    if (!runSel) return
    setBaixando(arquivo)
    try {
      await api.julgamentoBaixarCsv(runSel, arquivo)
    } catch (e) {
      setErro(e)
    } finally {
      setBaixando('')
    }
  }

  const dadosHistorico = useMemo(() => (
    historico.map((h) => {
      const linha = { run_id: h.run_id, rotulo: h.run_id.slice(0, 15) }
      for (const m of METRICAS_LINHA) {
        linha[m.chave] = h[m.chave] != null ? Number((h[m.chave] * 100).toFixed(1)) : null
      }
      return linha
    })
  ), [historico])

  const idxRun = historico.findIndex((h) => h.run_id === runSel)
  const atualHist = idxRun >= 0 ? historico[idxRun] : null
  const anteriorHist = idxRun > 0 ? historico[idxRun - 1] : null

  const resumoGeral = useMemo(() => {
    const mapa = {}
    for (const r of detalhe?.resumo || []) {
      if (r.recorte === 'geral') mapa[r.metrica] = r.media
    }
    return mapa
  }, [detalhe])

  const porBase = useMemo(() => agruparPorRecorte(detalhe?.resumo, 'base'), [detalhe])
  const porTipo = useMemo(() => agruparPorRecorte(detalhe?.resumo, 'tipo'), [detalhe])

  const casosFiltrados = useMemo(() => {
    const q = busca.trim().toLowerCase()
    return (detalhe?.casos || []).filter((c) => {
      if (filtroBase && c.base_esperada !== filtroBase && c.base_obtida !== filtroBase) return false
      if (filtroTipo && c.tipo !== filtroTipo) return false
      if (soBaixas) {
        const minNota = menorNotaCaso(c)
        if ((minNota == null || minNota > 2) && !c.erro && !c.violou_nao_deve_conter) return false
      }
      if (q) {
        const alvo = `${c.id} ${c.pergunta} ${c.resposta}`.toLowerCase()
        if (!alvo.includes(q)) return false
      }
      return true
    })
  }, [detalhe, busca, filtroBase, filtroTipo, soBaixas])

  const basesDisponiveis = useMemo(() => {
    const s = new Set()
    for (const c of detalhe?.casos || []) {
      if (c.base_esperada) s.add(c.base_esperada)
    }
    return Array.from(s).sort()
  }, [detalhe])

  const tiposDisponiveis = useMemo(() => {
    const s = new Set()
    for (const c of detalhe?.casos || []) {
      if (c.tipo) s.add(c.tipo)
    }
    return Array.from(s).sort()
  }, [detalhe])

  const pctProgresso = statusJob?.total
    ? Math.min(100, Math.round((statusJob.feitos / statusJob.total) * 100))
    : 0

  const datasetSelecionado = datasets?.find((d) => d.arquivo === datasetSel)

  return (
    <div className="space-y-6">
      <Erro erro={erro} />

      <Cartao
        titulo="Execução com LLM-as-a-Judge"
        subtitulo="Avalia recuperação, roteamento e qualidade da resposta gerada (fidelidade, relevância e correção de 1 a 5)."
        icone={Scale}
      >
        {datasets === null ? (
          <Carregando texto="Procurando datasets em datasets/..." />
        ) : datasets.length === 0 ? (
          <Vazio
            icone={FileSpreadsheet}
            titulo="Nenhum dataset em datasets/"
            texto="Coloque um arquivo JSON no formato de avaliação na pasta datasets/ para rodar o LLM juiz por aqui ou pela CLI."
          />
        ) : (
          <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-end gap-3">
              <label className="min-w-[260px] flex-1 text-xs font-medium text-slate-600">
                Dataset
                <select
                  value={datasetSel}
                  onChange={(e) => setDatasetSel(e.target.value)}
                  disabled={statusJob?.rodando}
                  className="mt-1 block h-9 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-800 focus:border-marca-500 focus:outline-none"
                >
                  {datasets.map((d) => (
                    <option key={d.arquivo} value={d.arquivo}>
                      {d.arquivo} · {d.valido ? `${d.nome} v${d.versao} (${d.total} casos, ${d.revisados} revisados)` : `INVÁLIDO: ${d.erro}`}
                    </option>
                  ))}
                </select>
              </label>

              <label className="w-28 text-xs font-medium text-slate-600">
                Limite (opcional)
                <input
                  type="number"
                  min={1}
                  placeholder="Todos"
                  value={limite}
                  onChange={(e) => setLimite(e.target.value)}
                  disabled={statusJob?.rodando}
                  className="mt-1 block h-9 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-800 focus:border-marca-500 focus:outline-none"
                />
              </label>

              <div className="pb-1.5">
                <Interruptor
                  ligado={soRevisados}
                  aoMudar={setSoRevisados}
                  rotulo="Só revisados"
                  desabilitado={statusJob?.rodando}
                />
              </div>

              <Botao
                onClick={iniciar}
                carregando={statusJob?.rodando}
                disabled={!datasetSel || (datasetSelecionado && !datasetSelecionado.valido)}
                icone={Play}
              >
                Rodar avaliação com juiz
              </Botao>
            </div>

            {statusJob?.rodando && (
              <div className="rounded-lg border border-marca-200 bg-marca-50/60 p-3">
                <div className="mb-1.5 flex items-center justify-between text-xs font-medium text-marca-800">
                  <span>Avaliando casos com o A2 e o LLM juiz...</span>
                  <span className="tabular-nums">{statusJob.feitos}/{statusJob.total} ({pctProgresso}%)</span>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-marca-100">
                  <div className="h-full bg-marca-600 transition-all duration-300" style={{ width: `${pctProgresso}%` }} />
                </div>
              </div>
            )}
          </div>
        )}
      </Cartao>

      {historico.length > 0 && (
        <Cartao titulo="Histórico das execuções" subtitulo="Evolução das métricas agregadas (0–100%) ao longo das execuções">
          <div className="h-72">
            <ResponsiveContainer>
              <LineChart data={dadosHistorico} margin={{ left: -12, right: 16, top: 8 }}>
                <CartesianGrid vertical={false} stroke="#f1f5f9" />
                <XAxis dataKey="rotulo" tick={{ fontSize: 11, fill: '#64748b' }} />
                <YAxis domain={[0, 100]} tickFormatter={(v) => `${v}%`} tick={{ fontSize: 11, fill: '#64748b' }} />
                <Tooltip formatter={(v) => (v != null ? `${v}%` : '—')} contentStyle={{ borderRadius: 8, fontSize: 12 }} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                {METRICAS_LINHA.map((m) => (
                  <Line key={m.chave} type="monotone" dataKey={m.chave} name={m.nome} stroke={m.cor} strokeWidth={2} dot={{ r: 3 }} connectNulls />
                ))}
              </LineChart>
            </ResponsiveContainer>
          </div>
        </Cartao>
      )}

      {historico.length === 0 ? (
        <Cartao>
          <Vazio
            icone={Sparkles}
            titulo="Nenhuma execução registrada ainda"
            texto="Quando você rodar a avaliação pela CLI ou pelo botão acima, os resultados e CSVs aparecerão aqui."
          />
        </Cartao>
      ) : (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-5 py-3.5 shadow-cartao">
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">Execução</span>
              <select
                value={runSel}
                onChange={(e) => setRunSel(e.target.value)}
                className="h-9 rounded-lg border border-slate-300 bg-white px-3 text-sm font-medium text-slate-800"
              >
                {[...historico].reverse().map((h) => (
                  <option key={h.run_id} value={h.run_id}>
                    {h.run_id} · {h.dataset} ({h.casos} casos · {h.modelo_juiz})
                  </option>
                ))}
              </select>
              {detalhe?.meta && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <Selo tom="info">agente {detalhe.meta.modelo_agente ?? 'extrativo'}</Selo>
                  <Selo tom="marca">juiz {detalhe.meta.modelo_juiz ?? 'sem juiz'}</Selo>
                  {detalhe.meta.versao_prompt && <Selo>prompt {detalhe.meta.versao_prompt}</Selo>}
                  {detalhe.meta.commit_git && <Selo>{detalhe.meta.commit_git}</Selo>}
                  {detalhe.meta.criado_em && <span className="text-xs text-slate-500">{dataHora(detalhe.meta.criado_em)}</span>}
                </div>
              )}
            </div>
            <div className="flex items-center gap-2">
              <Botao variante="secundario" tamanho="sm" icone={Download} carregando={baixando === 'casos'} onClick={() => baixar('casos')}>
                casos.csv
              </Botao>
              <Botao variante="secundario" tamanho="sm" icone={Download} carregando={baixando === 'resumo'} onClick={() => baixar('resumo')}>
                resumo.csv
              </Botao>
            </div>
          </div>

          {carregandoDetalhe ? (
            <Carregando texto="Carregando detalhes da execução..." />
          ) : detalhe && (
            <>
              <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
                <Kpi
                  rotulo="Fidelidade"
                  valor={pct(resumoGeral.fidelidade, 1)}
                  icone={ShieldCheck}
                  tom="marca"
                  detalhe={textoDelta(atualHist?.fidelidade, anteriorHist?.fidelidade) ?? 'sustentada pelos trechos'}
                  dica={DICAS_METRICAS.fidelidade}
                />
                <Kpi
                  rotulo="Relevância da resposta"
                  valor={pct(resumoGeral.relevancia_resposta, 1)}
                  icone={Sparkles}
                  tom="info"
                  detalhe={textoDelta(atualHist?.relevancia_resposta, anteriorHist?.relevancia_resposta) ?? 'atende à pergunta'}
                  dica={DICAS_METRICAS.relevancia_resposta}
                />
                <Kpi
                  rotulo="Correção"
                  valor={pct(resumoGeral.correcao, 1)}
                  icone={CheckCircle2}
                  tom="ok"
                  detalhe={textoDelta(atualHist?.correcao, anteriorHist?.correcao) ?? 'referência e fatos'}
                  dica={DICAS_METRICAS.correcao}
                />
                <Kpi
                  rotulo="Relevância do contexto"
                  valor={pct(resumoGeral.relevancia_contexto, 1)}
                  icone={Crosshair}
                  tom="neutro"
                  detalhe={textoDelta(atualHist?.relevancia_contexto, anteriorHist?.relevancia_contexto) ?? 'trechos úteis'}
                  dica={DICAS_METRICAS.relevancia_contexto}
                />
                <Kpi
                  rotulo="Recall@3"
                  valor={pct(resumoGeral.recall_3, 1)}
                  icone={Crosshair}
                  tom="ok"
                  detalhe={textoDelta(atualHist?.recall_3, anteriorHist?.recall_3) ?? 'relevantes no top-3'}
                  dica={DICAS_METRICAS.recall_3}
                />
                <Kpi
                  rotulo="Base certa"
                  valor={pct(resumoGeral.base_correta, 1)}
                  icone={Route}
                  tom="info"
                  detalhe={textoDelta(atualHist?.base_correta, anteriorHist?.base_correta) ?? 'roteamento entre bases'}
                  dica={DICAS_METRICAS.base_correta}
                />
                <Kpi
                  rotulo="Abstenção correta"
                  valor={pct(resumoGeral.abstencao_correta, 1)}
                  icone={AlertTriangle}
                  tom="alerta"
                  detalhe={textoDelta(atualHist?.abstencao_correta, anteriorHist?.abstencao_correta) ?? 'casos fora do escopo'}
                  dica={DICAS_METRICAS.abstencao_correta}
                />
                <Kpi
                  rotulo="Fundamentação léxica"
                  valor={pct(resumoGeral.fundamentacao, 1)}
                  icone={ShieldCheck}
                  tom="neutro"
                  detalhe={textoDelta(atualHist?.fundamentacao, anteriorHist?.fundamentacao) ?? 'apoio nas fontes citadas'}
                  dica={DICAS_METRICAS.fundamentacao}
                />
              </div>

              <div className="grid gap-6 xl:grid-cols-2">
                <Cartao titulo="Desempenho por base" subtitulo="Médias normalizadas (0–100%)">
                  {porBase.length === 0 ? <Vazio titulo="Sem dados por base" /> : (
                    <div className="h-72">
                      <ResponsiveContainer>
                        <BarChart data={porBase} margin={{ left: -12, right: 12, top: 8 }}>
                          <CartesianGrid vertical={false} stroke="#f1f5f9" />
                          <XAxis dataKey="nome" tick={{ fontSize: 11, fill: '#475569' }} />
                          <YAxis domain={[0, 100]} tickFormatter={(v) => `${v}%`} tick={{ fontSize: 11, fill: '#64748b' }} />
                          <Tooltip formatter={(v) => (v != null ? `${v}%` : '—')} contentStyle={{ borderRadius: 8, fontSize: 12 }} />
                          <Legend wrapperStyle={{ fontSize: 11 }} />
                          {METRICAS_BARRAS.map((m) => (
                            <Bar key={m.chave} dataKey={m.chave} name={m.nome} fill={m.cor} radius={[4, 4, 0, 0]} />
                          ))}
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  )}
                </Cartao>

                <Cartao titulo="Desempenho por tipo de caso" subtitulo="Factual, paráfrase, situacional, multi-trecho...">
                  {porTipo.length === 0 ? <Vazio titulo="Sem dados por tipo" /> : (
                    <div className="h-72">
                      <ResponsiveContainer>
                        <BarChart data={porTipo} margin={{ left: -12, right: 12, top: 8 }}>
                          <CartesianGrid vertical={false} stroke="#f1f5f9" />
                          <XAxis dataKey="nome" tick={{ fontSize: 11, fill: '#475569' }} />
                          <YAxis domain={[0, 100]} tickFormatter={(v) => `${v}%`} tick={{ fontSize: 11, fill: '#64748b' }} />
                          <Tooltip formatter={(v) => (v != null ? `${v}%` : '—')} contentStyle={{ borderRadius: 8, fontSize: 12 }} />
                          <Legend wrapperStyle={{ fontSize: 11 }} />
                          {METRICAS_BARRAS.map((m) => (
                            <Bar key={m.chave} dataKey={m.chave} name={m.nome} fill={m.cor} radius={[4, 4, 0, 0]} />
                          ))}
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  )}
                </Cartao>
              </div>

              <Cartao
                titulo="Casos avaliados"
                subtitulo={`${casosFiltrados.length} de ${detalhe.casos.length} caso(s) · clique para abrir a gaveta com contextos e justificativas`}
                corpo="p-0"
                acoes={(
                  <div className="flex flex-wrap items-center gap-2">
                    <input
                      type="text"
                      value={busca}
                      onChange={(e) => setBusca(e.target.value)}
                      placeholder="Buscar ID ou pergunta..."
                      className="h-8 rounded-lg border border-slate-300 px-2.5 text-xs text-slate-700"
                    />
                    <select value={filtroBase} onChange={(e) => setFiltroBase(e.target.value)} className="h-8 rounded-lg border border-slate-300 bg-white px-2 text-xs text-slate-700">
                      <option value="">Todas as bases</option>
                      {basesDisponiveis.map((b) => <option key={b} value={b}>{nomeBase(b)}</option>)}
                    </select>
                    <select value={filtroTipo} onChange={(e) => setFiltroTipo(e.target.value)} className="h-8 rounded-lg border border-slate-300 bg-white px-2 text-xs text-slate-700">
                      <option value="">Todos os tipos</option>
                      {tiposDisponiveis.map((t) => <option key={t} value={t}>{t}</option>)}
                    </select>
                    <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-700">
                      <input type="checkbox" checked={soBaixas} onChange={(e) => setSoBaixas(e.target.checked)} className="rounded border-slate-300" />
                      Nota ≤ 2 / erro
                    </label>
                  </div>
                )}
              >
                {casosFiltrados.length === 0 ? <Vazio titulo="Nenhum caso corresponde aos filtros" /> : (
                  <div className="rolagem max-h-[500px] overflow-auto">
                    <table className="min-w-full text-left text-xs">
                      <thead className="sticky top-0 bg-slate-50 text-slate-500">
                        <tr>
                          <th className="px-4 py-2.5">Caso</th>
                          <th className="px-3 py-2.5">Tipo</th>
                          <th className="px-3 py-2.5">Base</th>
                          <th className="px-3 py-2.5"><Dica texto={DICAS_METRICAS.ir} posicao="baixo"><span>IR</span></Dica></th>
                          <th className="px-3 py-2.5"><Dica texto={DICAS_METRICAS.fidelidade} posicao="baixo"><span>Fidel.</span></Dica></th>
                          <th className="px-3 py-2.5"><Dica texto={DICAS_METRICAS.relevancia_resposta} posicao="baixo"><span>Relev.</span></Dica></th>
                          <th className="px-3 py-2.5"><Dica texto={DICAS_METRICAS.correcao} posicao="baixo"><span>Corr.</span></Dica></th>
                          <th className="px-3 py-2.5"><Dica texto={DICAS_METRICAS.relevancia_contexto} posicao="baixo"><span>Ctx.</span></Dica></th>
                          <th className="px-3 py-2.5"><Dica texto={DICAS_METRICAS.fatos} posicao="baixo" alinhamento="direita"><span>Fatos</span></Dica></th>
                          <th className="px-4 py-2.5"><Dica texto={DICAS_METRICAS.modo} posicao="baixo" alinhamento="direita"><span>Modo</span></Dica></th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {casosFiltrados.map((c) => {
                          const minNota = menorNotaCaso(c)
                          const destaque = (minNota != null && minNota <= 2) || !!c.erro || !!c.violou_nao_deve_conter
                          return (
                            <tr
                              key={c.id}
                              onClick={() => setCasoAberto(c)}
                              className={`cursor-pointer transition-colors hover:bg-slate-50 ${destaque ? 'bg-rose-50/50' : ''}`}
                            >
                              <td className="max-w-xs px-4 py-2.5">
                                <div className="font-mono font-medium text-slate-900">{c.id}</div>
                                <div className="truncate text-slate-600">{c.pergunta}</div>
                              </td>
                              <td className="px-3 py-2.5"><Selo>{c.tipo}</Selo></td>
                              <td className="px-3 py-2.5">
                                {c.base_obtida ? <Selo classe={BASES[c.base_obtida]?.classe}>{nomeBase(c.base_obtida)}</Selo> : <span className="text-slate-400">—</span>}
                              </td>
                              <td className="px-3 py-2.5 tabular-nums text-slate-700">
                                {c.deve_responder ? (
                                  <span>R@3 {pct(c.recall_3)} · MRR {c.mrr ?? '—'}</span>
                                ) : (
                                  <Selo tom={c.abstencao_correta === 1 ? 'ok' : 'bloqueio'}>
                                    {c.abstencao_correta === 1 ? 'absteve' : 'respondeu'}
                                  </Selo>
                                )}
                              </td>
                              <td className="px-3 py-2.5"><Selo tom={notaTom(c.nota_fidelidade)}>{c.nota_fidelidade ?? '—'}</Selo></td>
                              <td className="px-3 py-2.5"><Selo tom={notaTom(c.nota_relevancia_resposta)}>{c.nota_relevancia_resposta ?? '—'}</Selo></td>
                              <td className="px-3 py-2.5"><Selo tom={notaTom(c.nota_correcao)}>{c.nota_correcao ?? '—'}</Selo></td>
                              <td className="px-3 py-2.5"><Selo tom={notaTom(c.nota_relevancia_contexto)}>{c.nota_relevancia_contexto ?? '—'}</Selo></td>
                              <td className="px-3 py-2.5 tabular-nums text-slate-700">{c.fatos_cobertos || '—'}</td>
                              <td className="px-4 py-2.5">
                                <div className="flex flex-wrap gap-1">
                                  <Selo>{rotuloModo(c.modo)}</Selo>
                                  {c.erro && <Selo tom="bloqueio">erro</Selo>}
                                  {c.violou_nao_deve_conter && <Selo tom="bloqueio">termo proibido</Selo>}
                                </div>
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </Cartao>
            </>
          )}
        </div>
      )}

      <Gaveta
        aberta={!!casoAberto}
        aoFechar={() => setCasoAberto(null)}
        titulo={casoAberto ? `Caso ${casoAberto.id}` : ''}
        subtitulo={casoAberto ? `${casoAberto.tipo} · dificuldade ${casoAberto.dificuldade} · ${rotuloModo(casoAberto.modo)} · agente ${ms(casoAberto.latencia_agente_ms)} · juiz ${ms(casoAberto.latencia_juiz_ms)}` : ''}
      >
        {casoAberto && (
          <div className="space-y-5">
            <div className="flex flex-wrap gap-2">
              {casoAberto.base_esperada && <Selo classe={BASES[casoAberto.base_esperada]?.classe}>esperada: {nomeBase(casoAberto.base_esperada)}</Selo>}
              {casoAberto.base_obtida && <Selo classe={BASES[casoAberto.base_obtida]?.classe}>obtida: {nomeBase(casoAberto.base_obtida)}</Selo>}
              {casoAberto.ids_relevantes && <Selo tom="info">gabarito: {casoAberto.ids_relevantes}</Selo>}
              {casoAberto.ids_trechos && <Selo tom="marca">citados: {casoAberto.ids_trechos}</Selo>}
              {casoAberto.fundamentacao != null && <Selo>fundamentação {pct(casoAberto.fundamentacao)}</Selo>}
              {casoAberto.violou_nao_deve_conter && <Selo tom="bloqueio">violou: {casoAberto.violacoes_nao_deve_conter}</Selo>}
            </div>

            {casoAberto.erro && (
              <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">{casoAberto.erro}</div>
            )}

            <Cartao titulo="Pergunta" corpo="p-4">
              <p className="whitespace-pre-wrap text-sm text-slate-800">{casoAberto.pergunta}</p>
            </Cartao>

            <div className="grid gap-4 lg:grid-cols-2">
              <Cartao titulo="Resposta do A2" corpo="p-4">
                <p className="whitespace-pre-wrap text-sm text-slate-800">{casoAberto.resposta || '—'}</p>
              </Cartao>
              <Cartao titulo="Resposta de referência" corpo="p-4">
                <p className="whitespace-pre-wrap text-sm text-slate-700">{casoAberto.resposta_referencia || '—'}</p>
              </Cartao>
            </div>

            <Cartao titulo="Avaliação do LLM Juiz" subtitulo={casoAberto.fatos_cobertos ? `Fatos obrigatórios cobertos: ${casoAberto.fatos_cobertos}` : undefined}>
              {casoAberto.nota_fidelidade == null ? (
                <p className="text-sm text-slate-500">Sem notas do juiz (execução com --sem-juiz, caso fora do escopo ou erro do juiz).</p>
              ) : (
                <div className="grid gap-3 md:grid-cols-2">
                  {[
                    ['Fidelidade', casoAberto.nota_fidelidade, casoAberto.just_fidelidade, DICAS_METRICAS.fidelidade],
                    ['Relevância da resposta', casoAberto.nota_relevancia_resposta, casoAberto.just_relevancia_resposta, DICAS_METRICAS.relevancia_resposta],
                    ['Correção', casoAberto.nota_correcao, casoAberto.just_correcao, DICAS_METRICAS.correcao],
                    ['Relevância do contexto', casoAberto.nota_relevancia_contexto, casoAberto.just_relevancia_contexto, DICAS_METRICAS.relevancia_contexto],
                  ].map(([rotulo, nota, just, dica]) => (
                    <div key={rotulo} className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                      <div className="flex items-center justify-between">
                        <Dica texto={dica} alinhamento="esquerda">
                          <span className="text-xs font-semibold text-slate-700">{rotulo}</span>
                        </Dica>
                        <Selo tom={notaTom(nota)}>{nota}/5</Selo>
                      </div>
                      <p className="mt-1.5 text-xs leading-relaxed text-slate-600">{just || '—'}</p>
                    </div>
                  ))}
                </div>
              )}
            </Cartao>

            <Cartao titulo="Contextos recuperados" corpo="p-4">
              {casoAberto.contextos ? (
                <pre className="rolagem max-h-72 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-900 p-3 text-xs text-slate-100">{casoAberto.contextos}</pre>
              ) : (
                <p className="text-sm text-slate-500">Nenhum trecho recuperado.</p>
              )}
            </Cartao>
          </div>
        )}
      </Gaveta>
    </div>
  )
}
