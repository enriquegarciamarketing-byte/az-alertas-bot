(function(){
var f=document.querySelector('form[data-calc]');if(!f)return;
var out=document.getElementById('res'),t=f.dataset.calc;
var e=function(x){return Math.round(x).toLocaleString('es-ES',{useGrouping:'always'})+' €'};
var e2=function(x){return x.toLocaleString('es-ES',{minimumFractionDigits:2,maximumFractionDigits:2,useGrouping:'always'})+' €'};
var v=function(n){var x=parseFloat(String(f.elements[n].value).replace(/\s/g,'').replace(',','.'));return isFinite(x)?x:0};
var c=function(x,a,b){return Math.min(b,Math.max(a,x))};
function bar(l,x,m,col){return '<div class="bar"><span><span>'+l+'</span><span>'+e(x)+'</span></span><i style="width:'+c(x/m*100,4,100)+'%;background:'+col+'"></i></div>'}
function fut(p,a,r,n){var m=Math.pow(1+r,1/12)-1,s=p;for(var i=0;i<n*12;i++)s=s*(1+m)+a;return s}
var R={
'interes-compuesto':function(){var p=c(v('p'),0,1e8),a=c(v('a'),0,1e6),r=c(v('r'),-50,50)/100,n=Math.round(c(v('n'),1,60)),i=c(v('i'),-5,30)/100;
 var s=fut(p,a,r,n),q=p+a*12*n,re=s/Math.pow(1+i,n),m=Math.max(s,q,1);
 return '<p>Dentro de '+n+(n==1?' año':' años')+' tendrías</p><div class="big">'+e(s)+'</div><div class="rows">'+bar('Lo que has puesto tú',q,m,'#F8D5D8')+bar(s>=q?'Lo que han puesto los intereses':'Lo que has perdido',Math.abs(s-q),m,'#F0BE50')+'</div><p>Con los precios subiendo un '+(i*100).toLocaleString('es-ES')+' % al año, eso compraría lo que hoy compras con <b>'+e(re)+'</b>.</p>'},
'hipoteca':function(){var p=c(v('p'),0,1e8),n=c(v('n'),1,50),eu=c(v('e'),-2,20),d=c(v('d'),0,10);
 var q=function(t){var i=Math.max(t,0)/1200,k=Math.round(n*12);return i?p*i/(1-Math.pow(1+i,-k)):p/k};
 var t=eu+d,a=q(t),b=q(t+1),z=q(t-1),fm=function(x){return Math.max(x,0).toLocaleString('es-ES',{maximumFractionDigits:2})+' %'},m=Math.max(b,1);
 return '<p>Tu cuota al '+fm(t)+' sería de</p><div class="big">'+e2(a)+'</div><div class="rows">'+bar('Si el euríbor baja un punto, al '+fm(t-1),z,m,'#F8D5D8')+bar('Ahora',a,m,'#F0BE50')+bar('Si sube un punto, al '+fm(t+1),b,m,'#D9596A')+'</div><p>Un punto más son <b>'+e2(b-a)+' más al mes</b>. Hasta el final pagarías '+e(a*Math.round(n*12)-p)+' en intereses si el tipo no cambiara.</p>'},
'comisiones':function(){var p=c(v('p'),0,1e8),a=c(v('a'),0,1e6),r=c(v('r'),-20,30)/100,n=Math.round(c(v('n'),1,60)),x=c(v('x'),0,10)/100,y=c(v('y'),0,10)/100;
 var A=fut(p,a,r-x,n),B=fut(p,a,r-y,n),m=Math.max(A,B,1),pc=function(z){return (z*100).toLocaleString('es-ES',{maximumFractionDigits:2})+' %'};
 return '<p>En '+n+(n==1?' año':' años')+', la diferencia de comisión se come</p><div class="big">'+e(Math.abs(A-B))+'</div><div class="rows">'+bar('Con un '+pc(x),A,m,'#F0BE50')+bar('Con un '+pc(y),B,m,'#F8D5D8')+'</div><p>Es el mismo dinero, el mismo tiempo y la misma rentabilidad antes de comisiones. Solo cambia lo que te cobran.</p>'}};
function go(){out.innerHTML=R[t]()}
f.addEventListener('input',go);f.addEventListener('submit',function(ev){ev.preventDefault();go()});go();
})();
